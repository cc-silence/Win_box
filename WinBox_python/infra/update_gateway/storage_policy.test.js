import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import {Readable} from "node:stream";
import {planReleaseCleanup,STORAGE_BUDGET,STORAGE_RESERVE} from "./storage_policy.mjs";
import {maintainStorage,acquireWriterLease} from "./r2_maintenance.mjs";
const old=new Date(Date.now()-3*86400000),recent=new Date();
const object=(Key,Size=100,LastModified=old)=>({Key,Size,LastModified,ETag:'"tag"'});
const cat=(version,key,blobs)=>({version,key,blobs});
const archive=version=>"files/"+"a".repeat(64)+"/WinBox_v"+version+"_20261020_0800.zip";
function fixture() {
  const catalog1=cat("2.1.1_alpha","catalog/"+"1".repeat(64)+".json",["blobs/"+"1".repeat(64)+".z","blobs/"+"4".repeat(64)+".z"]);
  const catalog2=cat("2.1.2_alpha","catalog/"+"2".repeat(64)+".json",["blobs/"+"2".repeat(64)+".z"]);
  const catalog3=cat("2.1.3_alpha","catalog/"+"3".repeat(64)+".json",["blobs/"+"3".repeat(64)+".z"]);
  const stable=cat("2.1.0","catalog/"+"5".repeat(64)+".json",["blobs/"+"4".repeat(64)+".z"]);
  const catalogs=[catalog1,catalog2,catalog3,stable];
  const objects=[...catalogs.map(c=>object(c.key)),...catalogs.map(c=>object(archive(c.version),180_000_000)),
    ...[1,2,3,4].map(n=>object("blobs/"+String(n).repeat(64)+".z",50_000_000)),object("offline/common/keep",60_000_000),object("unknown/keep",60_000_000)];
  return {catalogs,objects};
}
test("old alpha group and private blob are retired, shared and unknown objects survive",()=>{
  const result=planReleaseCleanup({...fixture(),allEligible:true});
  assert.deepEqual(result.removedVersions,["2.1.1_alpha","2.1.2_alpha"]);
  const removed=new Set(result.objects.map(o=>o.Key));
  assert(removed.has(archive("2.1.1_alpha")));assert(removed.has("blobs/"+"1".repeat(64)+".z"));
  assert(!removed.has("blobs/"+"4".repeat(64)+".z"));assert(!removed.has("offline/common/keep"));assert(!removed.has("unknown/keep"));
});
test("capacity anticipates incoming bytes and stops selecting after space is sufficient",()=>{
  const result=planReleaseCleanup({...fixture(),addedBytes:30_000_000});
  assert(result.reclaimedBytes>0);assert(result.fits);assert(result.afterBytes+result.addedBytes+STORAGE_RESERVE<=STORAGE_BUDGET);
});
test("explicit channel protection and incoming references override removal",()=>{
  const f=fixture();const key="blobs/"+"1".repeat(64)+".z";
  assert(!planReleaseCleanup({...f,allEligible:true,protectedKeys:[key]}).objects.some(o=>o.Key===key));
  const guarded=planReleaseCleanup({...f,allEligible:true,protectedVersions:["2.1.1_alpha"]});
  assert(!guarded.objects.some(item=>item.Key===archive("2.1.1_alpha")));
  assert(guarded.removedVersions.includes("2.1.2_alpha"));
});
test("recent alpha does not bypass the one-version limit",()=>{
  const f=fixture();f.objects.find(o=>o.Key===archive("2.1.1_alpha")).LastModified=recent;
  assert.deepEqual(planReleaseCleanup({...f,allEligible:true}).removedVersions,["2.1.1_alpha","2.1.2_alpha"]);
});
test("unchanged under-budget inventories do not trigger cleanup",()=>{
  const f=fixture();f.objects=f.objects.map(o=>({...o,Size:10}));
  assert.equal(planReleaseCleanup(f).objects.length,0);
});
function store() {
  const {privateKey,publicKey}=crypto.generateKeyPairSync("ed25519");
  const publicText=publicKey.export({format:"der",type:"spki"}).subarray(-32).toString("base64");
  const entries=new Map(),calls=[];let brokenBackup=false,channelRace=false;
  const add=(key,data)=>{
    const body=Buffer.from(data),etag='"'+crypto.createHash('md5').update(body).digest('hex')+'"';
    entries.set(key,{body,etag,date:old});return key;
  };
  const blob=text=>{const body=Buffer.from(text),hash=crypto.createHash('sha256').update(body).digest('hex');return add('blobs/'+hash+'.z',body);};
  const shared=blob('shared stable resource'),unshared=blob('old alpha resource');
  const data={};
  for(const version of ['2.1.0','2.1.1_alpha','2.1.2_alpha','2.1.3_alpha']) {
    const zip=Buffer.from('verified zip '+version),sha=crypto.createHash('sha256').update(zip).digest('hex');
    const key=add('files/'+sha+'/WinBox_v'+version+'_20261020_0800.zip',zip);
    const catalog=Buffer.from(JSON.stringify({schema:1,version,files:[{blob_sha256:(version==='2.1.1_alpha'?unshared:shared).split('/')[1].slice(0,-2)}]}));
    const hash=crypto.createHash('sha256').update(catalog).digest('hex');
    add('catalog/'+hash+'.json',catalog);data[version]={version,url:'https://example.com/'+key,catalog_sha256:hash};
  }
  const signed=payload=>{const sorted=Object.fromEntries(Object.keys(payload).sort().map(k=>[k,payload[k]]));return JSON.stringify({payload,signature:crypto.sign(null,Buffer.from(JSON.stringify(sorted)),privateKey).toString('base64')});};
  add('channel/manifest.json',signed(data['2.1.3_alpha']));add('channel/stable.json',signed(data['2.1.0']));add('offline/keep','offline bytes');
  const list=async()=>[...entries].map(([Key,o])=>({Key,Size:o.body.length,ETag:o.etag,LastModified:o.date}));
  const send=async command=>{
    const kind=command.constructor.name,input=command.input,key=input.Key;calls.push([kind,key]);
    const current=entries.get(key);
    if(kind==='GetObjectCommand'||kind==='HeadObjectCommand') {
      if(!current)throw Object.assign(new Error('missing'),{name:'NoSuchKey'});
      if(input.IfMatch&&input.IfMatch!==current.etag)throw new Error('PreconditionFailed');
      let body=current.body;
      if(kind==='GetObjectCommand'&&key===unshared) {
        if(brokenBackup)body=Buffer.alloc(body.length,0);
        if(channelRace)entries.get('channel/manifest.json').etag='changed';
      }
      return {Body:Readable.from([body]),ETag:current.etag,ContentLength:current.body.length};
    }
    if(kind==='PutObjectCommand') {
      if(input.IfNoneMatch==='*'&&current)throw new Error('PreconditionFailed');
      if(input.IfMatch&&input.IfMatch!==current?.etag)throw new Error('PreconditionFailed');
      add(key,input.Body);return {};
    }
    if(kind==='DeleteObjectCommand'){entries.delete(key);return {};}
    throw new Error(kind);
  };
  return {send,list,publicText,entries,calls,unshared,shared,setBroken:()=>{brokenBackup=true;},setRace:()=>{channelRace=true;}};
}
function temp(t) {
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'winbox-cleanup-test-'));
  t.after(()=>{assert(path.resolve(directory).startsWith(path.resolve(os.tmpdir())+path.sep+'winbox-cleanup-test-'));fs.rmSync(directory,{recursive:true});});return directory;
}
async function run(s,root,dryRun=false) {return maintainStorage({send:s.send,list:s.list,bucket:'test',publicKey:s.publicText,objects:await s.list(),allEligible:true,dryRun,backupRoot:root});}
test("real IO plan backs up bytes before deleting and verifies surviving storage",async t=>{
  const s=store(),root=path.join(temp(t),'backup'),result=await run(s,root);
  assert.equal(result.report.status,'cleaned');assert(!s.entries.has(s.unshared));assert(s.entries.has(s.shared));assert(s.entries.has('offline/keep'));
  assert(fs.readFileSync(path.join(root,s.unshared)).equals(Buffer.from('old alpha resource')));
  const firstDelete=s.calls.findIndex(([kind])=>kind==='DeleteObjectCommand');
  assert(s.calls.slice(0,firstDelete).some(([kind,key])=>kind==='GetObjectCommand'&&key===s.unshared));
  assert.equal(JSON.parse(fs.readFileSync(path.join(root,'cleanup.json'))).status,'cleaned');
});
test("dry-run performs no deletion or local backup writes",async t=>{
  const s=store(),root=path.join(temp(t),'absent'),result=await run(s,root,true);
  assert.equal(result.report.status,'planned');assert(!fs.existsSync(root));assert(!s.calls.some(([kind])=>kind==='DeleteObjectCommand'));
});
test("damaged backup prevents all remote deletions",async t=>{
  const s=store();s.setBroken();await assert.rejects(()=>run(s,path.join(temp(t),'backup')),/fingerprint/);
  assert(!s.calls.some(([kind])=>kind==='DeleteObjectCommand'));assert(s.entries.has(s.unshared));
});
test("channel race prevents deletion",async t=>{
  const s=store();s.setRace();await assert.rejects(()=>run(s,path.join(temp(t),'backup')),/channel changed/);
  assert(!s.calls.some(([kind])=>kind==='DeleteObjectCommand'));
});
test("writer lease excludes another publisher and releases only its own lock",async()=>{
  const s=store();const release=await acquireWriterLease(s.send,'test');
  await assert.rejects(()=>acquireWriterLease(s.send,'test'),/Another publisher/);
  await release();assert(!s.entries.has('maintenance/publisher.lock'));
});
test("expired owner never removes a successor lease",async()=>{
  const s=store();let now=Date.now();const original=await acquireWriterLease(s.send,'test',()=>now);
  now+=31*60*1000;await assert.rejects(()=>acquireWriterLease(s.send,'test',()=>now),/Another publisher/);
  now+=30*60*1000;const successor=await acquireWriterLease(s.send,'test',()=>now);
  await original();assert(s.entries.has('maintenance/publisher.lock'));await successor();assert(!s.entries.has('maintenance/publisher.lock'));
});

test("retention keeps only latest alpha and latest stable version",()=>{
  const versions=["2.1.0","2.2.0","2.3.0","2.4.0","2.5.1_alpha","2.5.2_alpha"];
  const objects=versions.map(version=>object(archive(version),10,recent));
  const plan=planReleaseCleanup({objects,catalogs:[],allEligible:true});
  assert.deepEqual(plan.removedVersions,["2.1.0","2.2.0","2.3.0","2.5.1_alpha"]);
  assert.deepEqual(plan.retention,{alpha:1,stable:1});
  const removed=new Set(plan.objects.map(item=>item.Key));
  assert.deepEqual(objects.filter(item=>!removed.has(item.Key)).map(item=>item.Key.match(/WinBox_v(.+)_20261020_0800.zip$/)[1]),["2.4.0","2.5.2_alpha"]);
});
test("numeric version order and other prerelease types remain safe",()=>{
  const versions=["2.1.9_alpha","2.1.10_alpha","2.0.0","2.9.0","2.10.0","3.0.0_beta"];
  const objects=versions.map(version=>object(archive(version),10));
  const plan=planReleaseCleanup({objects,catalogs:[],allEligible:true});
  assert.deepEqual(plan.removedVersions,["2.0.0","2.1.9_alpha","2.9.0"]);
  assert(!plan.objects.some(item=>item.Key===archive("3.0.0_beta")));
});
test("under-budget publish skips early deletion and post-publish retention still runs",async t=>{
  const s=store();
  const early=await maintainStorage({send:s.send,list:s.list,bucket:"test",publicKey:s.publicText,objects:await s.list(),backupRoot:path.join(temp(t),"unused")});
  assert.equal(early.report.status,"not-needed");
  const late=await run(s,path.join(temp(t),"backup"));
  assert.deepEqual(late.report.removedVersions,["2.1.1_alpha","2.1.2_alpha"]);
  const packages=(await s.list()).filter(item=>item.Key.startsWith("files/")).map(item=>item.Key);
  assert.equal(packages.length,2);
  assert(packages.some(key=>key.includes("2.1.3_alpha")));
  assert(packages.some(key=>key.includes("2.1.0_")));
});


test("verified recovery cache avoids a second archive download",async t=>{
  const s=store(),directory=temp(t),root=path.join(directory,'backup');
  const plan=await run(s,root,true);
  const archive=plan.report.objects.find(row=>row.key.startsWith('files/'));
  const cached=path.join(directory,'verified-recovery',archive.key);
  fs.mkdirSync(path.dirname(cached),{recursive:true});fs.writeFileSync(cached,s.entries.get(archive.key).body);
  s.calls.length=0;
  const result=await run(s,root);
  assert.equal(result.report.status,'cleaned');
  assert.equal(s.calls.some(([kind,key])=>kind==='GetObjectCommand'&&key===archive.key),false);
  assert.equal(fs.readFileSync(path.join(root,archive.key)).equals(fs.readFileSync(cached)),true);
});

test("damaged recovery cache blocks every deletion",async t=>{
  const s=store(),directory=temp(t),root=path.join(directory,'backup');
  const plan=await run(s,root,true);
  const archive=plan.report.objects.find(row=>row.key.startsWith('files/'));
  const cached=path.join(directory,'verified-recovery',archive.key);
  fs.mkdirSync(path.dirname(cached),{recursive:true});fs.writeFileSync(cached,Buffer.alloc(archive.size,0));
  s.calls.length=0;
  await assert.rejects(run(s,root),/Recovery cache fingerprint mismatch/);
  assert.equal(s.calls.some(([kind])=>kind==='DeleteObjectCommand'),false);
});
