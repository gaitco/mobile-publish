/* Read-only Firebase CLI bridge. Credentials stay in the CLI's protected auth store. */
'use strict';
const fs = require('fs');
const path = require('path');
let stage='initial', identityVerified=false;

function metrics(report, key) {
  return (report.groups || []).reduce((sum, group) => sum +
    (group.metrics || []).reduce((n, row) => n + Number(row[key] || 0), 0), 0);
}
function safeFrame(frame) {
  const text = value => typeof value === 'string' ? value.split(/[?#]/)[0].slice(0, 400) : '';
  return {file: text(frame.file), symbol: text(frame.symbol), library: text(frame.library),
    line: Number.isSafeInteger(Number(frame.line)) ? Number(frame.line) : 0,
    owner:text(frame.owner), blamed:frame.blamed === true};
}
async function main() {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const root = process.argv[2];
  const version = JSON.parse(fs.readFileSync(path.join(root, 'package.json'))).version;
  if (!/^15\./.test(version)) throw new Error('unsupported_cli');
  const load = name => require(path.join(root, 'lib', name));
  const account = load('auth').getProjectDefaultAccount(process.cwd()) || load('auth').getGlobalDefaultAccount();
  await load('requireAuth').requireAuth({...account, nonInteractive: true, project: input.project});
  const apps = load('management/apps');
  const platform = input.platform === 'ios' ? apps.AppPlatform.IOS : apps.AppPlatform.ANDROID;
  stage='app_inventory';
  const inventory = await apps.listFirebaseApps(input.project, platform);
  if (!inventory.some(app => app.appId === input.app_id)) throw new Error('wrong_app');
  stage='native_identity';
  const config = await apps.getAppConfig(input.app_id, platform);
  const contents = Buffer.from(config.configFileContents, 'base64').toString('utf8');
  let identity;
  if (input.platform === 'android') {
    const native = JSON.parse(contents);
    const client = native.client.find(item => item.client_info.mobilesdk_app_id === input.app_id);
    identity = client?.client_info.android_client_info.package_name;
    if (native.project_info.project_id !== input.project) throw new Error('wrong_project');
  } else {
    identity = contents.match(/<key>BUNDLE_ID<\/key>\s*<string>([^<]+)<\/string>/)?.[1];
    const project = contents.match(/<key>PROJECT_ID<\/key>\s*<string>([^<]+)<\/string>/)?.[1];
    const appId = contents.match(/<key>GOOGLE_APP_ID<\/key>\s*<string>([^<]+)<\/string>/)?.[1];
    if (project !== input.project || appId !== input.app_id) throw new Error('wrong_project');
  }
  if (identity !== input.identity) throw new Error('wrong_identity');
  identityVerified=true; stage='project_metadata';
  // Read the same Resource Manager endpoint used by the CLI, without its API-enable helper.
  const resource = new (load('apiv2').Client)({urlPrefix: load('api').resourceManagerOrigin(), apiVersion: 'v1'});
  const project = (await resource.get(`/projects/${input.project}`, {timeout: 10000})).body;
  const end = new Date(), start = new Date(end.getTime() - 89 * 86400000);
  const filter = {intervalStartTime: start.toISOString(), intervalEndTime: end.toISOString(),
    issueErrorTypes: input.platform === 'android' ? ['FATAL', 'NON_FATAL', 'ANR'] : ['FATAL', 'NON_FATAL']};
  const reports = load('crashlytics/reports');
  stage='crash_reports';
  const [top, summary] = await Promise.all([
    reports.getReport('topIssues', input.app_id, filter, 1000),
    reports.getReport('appSummary', input.app_id, filter, 1000)]);
  const issues = new Map();
  for (const group of top.groups || []) {
    if (!group.issue?.id) throw new Error('invalid_report');
    issues.set(group.issue.id, group.issue);
  }
  let historicalGap=false, samplesUnavailable=false;
  for (const id of input.retained_ids || []) {
    if (!issues.has(id)) {
      try { issues.set(id, await load('crashlytics/issues').getIssue(input.app_id, id)); }
      catch (_) { historicalGap=true; }
    }
  }
  const issueLimit=issues.size > 500;
  const samples = [...issues.values()].slice(0,500).map(issue => issue.sampleEvent).filter(Boolean);
  const events = [];
  stage='sample_events';
  for (let n = 0; n < samples.length; n += 100) {
    try { events.push(...(await load('crashlytics/events').batchGetEvents(input.app_id, samples.slice(n, n+100))).events); }
    catch (_) { samplesUnavailable=true; }
  }
  const normalized = [...issues.values()].map(issue => {
    const event = events.find(item => item.issue?.id === issue.id);
    const frames = [event?.blameFrame, ...(event?.exceptions || []).flatMap(item => item.frames || []),
      ...(event?.threads || []).filter(thread => thread.crashed).flatMap(thread => thread.frames || [])]
      .filter(Boolean).slice(0, 120).map(safeFrame);
    return {id: issue.id, kind: {FATAL:'fatal', NON_FATAL:'nonfatal', ANR:'anr'}[issue.errorType],
      frames, exception_types:(event?.exceptions || []).map(item => item.type).filter(Boolean),
      state:issue.state || 'STATE_UNSPECIFIED'};
  });
  return {identity:{project:input.project, app_id:input.app_id, identity},
    project_created_at: Date.parse(project.createTime)/1000, window_start:start.getTime()/1000,
    window_end:end.getTime()/1000, total_users:metrics(summary,'totalUsersCount'),
    total_events:metrics(summary,'eventsCount'), listed_events:metrics(top,'eventsCount'),
    truncated:historicalGap || issueLimit || Boolean(top.nextPageToken) || metrics(summary,'eventsCount') !== metrics(top,'eventsCount'),
    missing_symbols:samplesUnavailable || normalized.some(issue => {
      const named=frame => frame.symbol && !/^(0x|\?)|missing|redacted/i.test(frame.symbol);
      const relevant=issue.frames.filter(frame => /DEVELOPER|APPLICATION/.test(frame.owner) || frame.blamed || /(?:app\.so|App\.framework|Runner)/i.test(frame.library));
      return !relevant.length || relevant.some(frame => !named(frame));
    }),
    issues:normalized};
}
main().then(data => process.stdout.write(JSON.stringify(data))).catch(error => {
  // No Firebase raw error, auth header, config file or event is ever printed.
  const status = Number(error.status || error.context?.response?.statusCode || 0);
  process.stdout.write(JSON.stringify({failed:true, status, stage, identity_verified:identityVerified,
    reason:['wrong_app','wrong_project','wrong_identity','unsupported_cli','issue_limit','invalid_report'].includes(error.message)
      ? error.message : 'firebase_query_unavailable'}));
  process.exitCode = 1;
});
