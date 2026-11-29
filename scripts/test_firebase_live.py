"""Execute the real JS bridge in a VM with read-only fake Firebase modules."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

SCRIPT=Path(__file__).with_name('firebase_live.cjs')
HARNESS=r'''
const fs=require('fs'),vm=require('vm'),path=require('path');
const mode=process.argv[2],input={project:'prod-app',app_id:'1:123:android:abc',identity:'com.test.app',platform:'android',retained_ids:mode==='retained_missing'?['old-issue']:[]};
const frames=[{library:'libc.so',symbol:'abort',owner:'SYSTEM'},
 {library:'app.so',file:'lib/main.dart',symbol:mode==='resolved'?'App.start':'0x7fff',owner:'DEVELOPER',blamed:true}];
const event={issue:{id:'issue-1'},blameFrame:frames[1],exceptions:[{type:'StateError',exceptionMessage:'secret-pii-do-not-export',frames}],customKeys:{password:'secret-pii-do-not-export'}};
const modules={
 'auth':{getProjectDefaultAccount:()=>mode==='account_fallback'?undefined:{},getGlobalDefaultAccount:()=>({user:{email:'operator@example.invalid'}})},'requireAuth':{requireAuth:async options=>{if(mode==='account_fallback'&&!options.user)throw new Error('missing_user')}},
 'management/apps':{AppPlatform:{IOS:'IOS',ANDROID:'ANDROID'},listFirebaseApps:async()=>[{appId:input.app_id}],
 getAppConfig:async()=>({configFileContents:Buffer.from(JSON.stringify({project_info:{project_id:input.project},client:[{client_info:{mobilesdk_app_id:input.app_id,android_client_info:{package_name:input.identity}}}]})).toString('base64')})},
 'api':{resourceManagerOrigin:()=>''},'apiv2':{Client:class {async get(){return {body:{createTime:new Date(Date.now()-86400000).toISOString()}}}}},
 'crashlytics/reports':{getReport:async(name)=>name==='topIssues'?{groups:[{issue:{id:'issue-1',errorType:'FATAL',sampleEvent:'sample'},metrics:[{eventsCount:'1'}]}]}:{groups:[{metrics:[{eventsCount:mode==='truncated'?'2':'1',totalUsersCount:'3'}]}]}},
 'crashlytics/events':{batchGetEvents:async()=>({events:[event]})},
 'crashlytics/issues':{getIssue:async()=>{let e=new Error('unavailable');e.status=404;throw e;}}
};
let output='',status=0;
const context={Buffer,Date,Map,Number,JSON,Error,Boolean,Promise,
 process:{argv:['node','bridge','/fake'],cwd:()=>'/app',stdout:{write:value=>{output+=value}},get exitCode(){return status},set exitCode(value){status=value}},
 require:name=>name==='fs'?{readFileSync:p=>p===0?JSON.stringify(input):JSON.stringify({version:'15.14.0'})}:name==='path'?path:modules[name.slice(name.indexOf('/lib/')+5)]};
(async()=>{await vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);process.stdout.write(JSON.stringify({status,data:JSON.parse(output)}));})();
'''


@unittest.skipUnless(shutil.which('node'),'Node is required for JS bridge behavioral tests')
class FirebaseLiveTests(unittest.TestCase):
    def query(self,mode):
        result=subprocess.run(['node','-e',HARNESS,str(SCRIPT),mode],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def test_system_symbol_cannot_hide_missing_application_symbols(self):
        result=self.query('unresolved')
        self.assertEqual(result['status'],0)
        self.assertTrue(result['data']['missing_symbols'])

    def test_resolved_stack_is_usable_and_raw_personal_data_is_not_exported(self):
        result=self.query('resolved')
        self.assertFalse(result['data']['missing_symbols'])
        self.assertNotIn('secret-pii',json.dumps(result))
        self.assertEqual(result['data']['identity']['identity'],'com.test.app')

    def test_missing_project_login_uses_existing_authorized_operator_session(self):
        result=self.query('account_fallback')
        self.assertEqual(result['status'],0)
        self.assertEqual(result['data']['identity']['identity'],'com.test.app')

    def test_report_count_mismatch_is_incomplete(self):
        self.assertTrue(self.query('truncated')['data']['truncated'])

    def test_unavailable_retained_issue_preserves_new_observations_as_incomplete(self):
        result=self.query('retained_missing')
        self.assertEqual(result['status'],0)
        self.assertEqual(result['data']['issues'][0]['id'],'issue-1')
        self.assertTrue(result['data']['truncated'])


if __name__=='__main__':unittest.main()
