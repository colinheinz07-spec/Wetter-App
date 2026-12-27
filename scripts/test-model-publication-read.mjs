import assert from'node:assert/strict';import{createHash}from'node:crypto';import{publicationReader}from'./model-publication-read.mjs';
const repo='colinheinz07-spec/Wetter-App',token='test-token',branch='generated-native-ifs-de',file='index.json',path=branch+'/'+file,commit='a'.repeat(40),value={model:'IFS',run:'2026-12-26T12:00:00Z'},b=Buffer.from(JSON.stringify(value)),sha=createHash('sha1').update('blob '+b.length+'\0').update(b).digest('hex'),slot=1798354800000;
let traffic=[],rawStatus=503,changed=false,badHash=false,retryAfter=null,apiStatus=200,rawTimeout=false;
const make=(value,status=200,headers={})=>new Response(JSON.stringify(value),{status,headers});
function reader(maxFallback=24){traffic=[];return publicationReader({repo,token,maxFallback,fetcher:async(u,opts)=>{traffic.push(u);if(u.includes('raw.githubusercontent')){assert(!opts.headers?.Authorization);if(rawTimeout)throw Error('timeout');return make(value,rawStatus,retryAfter?{'Retry-After':retryAfter}:{})}assert.equal(opts.headers.Authorization,'Bearer test-token');if(u.includes('/git/ref/'))return make({ref:'refs/heads/'+branch,object:{type:'commit',sha:changed&&traffic.filter(x=>x.includes('/git/ref/')).length>1?'b'.repeat(40):commit}},apiStatus);assert(u.endsWith('?ref='+commit));return make({type:'file',path:file,encoding:'base64',sha:badHash?'f'.repeat(40):sha,size:b.length,content:b.toString('base64')},apiStatus)}})}
let read=reader();assert.deepEqual(await(await read(path,slot)).json(),value);assert.equal(traffic.length,4);
rawStatus=200;read=reader();assert.equal((await read(path,slot)).status,200);assert.equal(traffic.length,1);
for(const status of [403,404,429]){rawStatus=status;read=reader();assert.equal((await read(path,slot)).status,status);assert.equal(traffic.length,1)}
rawStatus=503;retryAfter='60';read=reader();assert.equal((await read(path,slot)).status,503);assert.equal(traffic.length,1);retryAfter=null;
changed=true;read=reader();assert.equal((await read(path,slot)).status,503);changed=false;
badHash=true;read=reader();assert.equal((await read(path,slot)).status,503);badHash=false;
apiStatus=429;read=reader();assert.equal((await read(path,slot)).status,503);apiStatus=200;
rawTimeout=true;read=reader();assert.deepEqual(await(await read(path,slot)).json(),value);rawTimeout=false;
read=reader(1);assert.equal((await read(path,slot)).status,200);assert.equal((await read(path,slot)).status,503);assert.equal(traffic.length,5);
read=reader();assert.equal((await read('main/private.key',slot)).status,400);assert.equal(traffic.length,0);
console.log('PASS metadata-only bounded exact alternate, unchanged ref, digest, no 403/429/Retry-After workaround');
