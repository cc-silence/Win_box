// Publisher-side maintenance. All removals have a verified local recovery copy and a shared writer lease.
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import {GetObjectCommand,PutObjectCommand,DeleteObjectCommand,HeadObjectCommand} from "@aws-sdk/client-s3";
import {verifyEnvelope,versionKey} from "./release_policy.mjs";
import {planReleaseCleanup,STORAGE_BUDGET,STORAGE_RESERVE} from "./storage_policy.mjs";
const HASH=/^[a-f0-9]{64}$/;
async function read(body,limit) {
  let size=0;const parts=[];
  for await(const block of body) {size+=block.length;if(size>limit)throw new Error("Maintenance object exceeds limit");parts.push(block);}
  return Buffer.concat(parts,size);
}
export async function acquireWriterLease(send,bucket,now=()=>Date.now()) {
  const Key="maintenance/publisher.lock",owner=crypto.randomUUID();
  let condition={IfNoneMatch:"*"};
  try {
    const current=await send(new GetObjectCommand({Bucket:bucket,Key}));
    const value=JSON.parse((await read(current.Body,4096)).toString("utf8"));
    if(value.schema!==1||!Number.isFinite(value.expiresAt)||value.expiresAt>now())throw new Error("Another publisher or cleanup is running");
    condition={IfMatch:current.ETag};
  }catch(error){if(error.name!=="NoSuchKey")throw error;}
  const expiresAt=now()+30*60*1000;
  const payload=Buffer.from(JSON.stringify({schema:1,owner,expiresAt}));
  await send(new PutObjectCommand({Bucket:bucket,Key,Body:payload,ContentType:"application/json",...condition}));
  return async()=>{
    // The bounded publisher finishes before expiry; an expired owner never removes a successor's lease.
    if(now()>=expiresAt)return;
    const current=await send(new GetObjectCommand({Bucket:bucket,Key}));
    const value=JSON.parse((await read(current.Body,4096)).toString("utf8"));
    if(value.owner!==owner)throw new Error("Publisher lease changed; preserving the new lease");
    await send(new DeleteObjectCommand({Bucket:bucket,Key}));
  };
}
function catalogRecord(data,key) {
  const match=/^catalog\/([a-f0-9]{64})\.json$/.exec(key);
  if(!match||crypto.createHash("sha256").update(data).digest("hex")!==match[1])throw new Error("Catalog fingerprint mismatch");
  const catalog=JSON.parse(data.toString("utf8"));versionKey(catalog.version);
  if(catalog.schema!==1||!Array.isArray(catalog.files)||catalog.files.length>12000)throw new Error("Invalid maintenance catalog");
  const blobs=catalog.files.map(file=>{
    if(!HASH.test(file.blob_sha256))throw new Error("Invalid catalog blob reference");
    return "blobs/"+file.blob_sha256+".z";
  });
  return {key,version:catalog.version,blobs};
}
async function activeChannels(send,bucket,publicKey) {
  const channels=[];
  for(const Key of ["channel/manifest.json","channel/stable.json"]) {
    try {
      const object=await send(new GetObjectCommand({Bucket:bucket,Key}));
      const data=await read(object.Body,65536);channels.push({key:Key,etag:object.ETag,payload:verifyEnvelope(data,publicKey)});
    }catch(error){if(error.name!=="NoSuchKey")throw error;}
  }
  if(!channels.some(channel=>channel.key==="channel/manifest.json"))throw new Error("No signed active publication to protect");
  return channels;
}
export async function maintainStorage({send,bucket,list,publicKey,objects,addedBytes=0,incoming=null,
    incomingCatalog=null,incomingKeys=[],allEligible=false,dryRun=false,backupRoot}) {
  const total=objects.reduce((sum,object)=>sum+object.Size,0);
  if(!allEligible&&total+addedBytes+STORAGE_RESERVE<=STORAGE_BUDGET)return {inventory:objects,report:{status:"not-needed",beforeBytes:total}};
  const channels=await activeChannels(send,bucket,publicKey);
  const protectedKeys=new Set(incomingKeys),protectedVersions=[];
  for(const {payload} of channels) {
    const url=new URL(payload.url);const key=url.pathname.slice(1);
    if(!/^files\/[a-f0-9]{64}\/WinBox_v[0-9A-Za-z_.-]+_\d{8}_\d{4}\.zip$/.test(key))throw new Error("Unsafe active package key");
    protectedKeys.add(key);protectedVersions.push(payload.version);
    if(payload.catalog_sha256) {
      if(!HASH.test(payload.catalog_sha256))throw new Error("Unsafe active catalog key");
      protectedKeys.add("catalog/"+payload.catalog_sha256+".json");
    }
  }
  if(incoming)protectedVersions.push(incoming.version);
  const catalogObjects=objects.filter(object=>/^catalog\/[a-f0-9]{64}\.json$/.test(object.Key));
  if(catalogObjects.length>512)throw new Error("Catalog inventory exceeds maintenance bound");
  const catalogs=[];
  for(let offset=0;offset<catalogObjects.length;offset+=4)await Promise.all(catalogObjects.slice(offset,offset+4).map(async object=>{
    const remote=await send(new GetObjectCommand({Bucket:bucket,Key:object.Key,IfMatch:object.ETag}));
    catalogs.push(catalogRecord(await read(remote.Body,8*1024*1024),object.Key));
  }));
  if(incomingCatalog)for(const key of incomingCatalog.blobs)protectedKeys.add(key);
  for(const {payload} of channels)if(payload.catalog_sha256) {
    const catalog=catalogs.find(item=>item.key==="catalog/"+payload.catalog_sha256+".json");
    if(!catalog||catalog.version!==payload.version)throw new Error("Active catalog is missing or inconsistent");
  }
  const plan=planReleaseCleanup({objects,catalogs,protectedKeys:[...protectedKeys],protectedVersions,addedBytes,allEligible});
  const report={...plan,objects:plan.objects.map(item=>({key:item.Key,size:item.Size,etag:item.ETag})),
    status:dryRun?"planned":"prepared",startedAt:new Date().toISOString()};
  if(dryRun)return {inventory:objects,report};
  if(!plan.fits)throw new Error("Protected releases cannot fit the 1 GB budget; upload stopped without deleting anything");
  if(!plan.objects.length)return {inventory:objects,report:{...report,status:"nothing-to-clean"}};
  const backup=path.resolve(backupRoot);fs.mkdirSync(backup,{recursive:true});
  if(fs.lstatSync(backup).isSymbolicLink())throw new Error("Linked maintenance backup directory");
  if(Number(fs.statfsSync(backup).bavail)*Number(fs.statfsSync(backup).bsize)<plan.reclaimedBytes+64*1024*1024)
    throw new Error("Not enough local disk space for cleanup recovery copies");
  const audit=path.join(backup,"cleanup.json");
  fs.writeFileSync(audit,JSON.stringify(report,null,2),{encoding:"utf8",flag:"wx"});
  const checkChannels=async()=>{
    const current=await activeChannels(send,bucket,publicKey);
    if(current.length!==channels.length||current.some(item=>!channels.some(before=>before.key===item.key&&before.etag===item.etag)))
      throw new Error("Active channel changed during cleanup; stopped safely");
  };
  report.deleted=[];
  try {
  // Back up every selected object before deleting the first one. Unknown paths are never eligible.
  for(let offset=0;offset<plan.objects.length;offset+=4)await Promise.all(plan.objects.slice(offset,offset+4).map(async object=>{
    if(typeof object.ETag!=="string"||!object.ETag)throw new Error("Cleanup target has no identity");
    const match=/^(?:files\/([a-f0-9]{64})\/WinBox_v[0-9A-Za-z_.-]+_\d{8}_\d{4}\.zip|catalog\/([a-f0-9]{64})\.json|blobs\/([a-f0-9]{64})\.z)$/.exec(object.Key);
    if(!match)throw new Error("Unsafe cleanup target");
    const target=path.join(backup,object.Key);fs.mkdirSync(path.dirname(target),{recursive:true});
    const cached=path.join(path.dirname(backup),"verified-recovery",object.Key);
    if(fs.existsSync(cached)) {
      let parent=cached;
      while(parent!==path.dirname(backup)) {
        if(fs.lstatSync(parent).isSymbolicLink())throw new Error("Linked recovery cache");
        parent=path.dirname(parent);
      }
      if(!fs.statSync(cached).isFile()||fs.statSync(cached).size!==object.Size)throw new Error("Recovery cache size mismatch");
      const digest=crypto.createHash("sha256");for await(const chunk of fs.createReadStream(cached))digest.update(chunk);
      if(digest.digest("hex")!==match.slice(1).find(Boolean))throw new Error("Recovery cache fingerprint mismatch");
      fs.copyFileSync(cached,target,fs.constants.COPYFILE_EXCL);return;
    }
    const temporary=target+".part";const file=fs.openSync(temporary,"wx");let count=0;const hash=crypto.createHash("sha256");let complete=false;
    try {
      // Bound each recovery request like archive verification, so slow links do not time out a whole ZIP.
      const partBytes=5*1024*1024;
      for(let start=0;start<object.Size;start+=partBytes) {
        const end=Math.min(object.Size-1,start+partBytes-1),expected=end-start+1;
        const response=await send(new GetObjectCommand({Bucket:bucket,Key:object.Key,IfMatch:object.ETag,...(object.Size>partBytes?{Range:`bytes=${start}-${end}`}:{})}));
        let received=0;
        try {
          if(object.Size>partBytes&&(response.ContentLength!==expected||response.ContentRange!==`bytes ${start}-${end}/${object.Size}`))
            throw new Error("Cleanup backup range mismatch");
          for await(const chunk of response.Body) {
            received+=chunk.length;count+=chunk.length;
            if(received>expected||count>object.Size)throw new Error("Cleanup backup exceeds listed size");
            hash.update(chunk);let offset=0;
            while(offset<chunk.length) {
              const written=fs.writeSync(file,chunk,offset,chunk.length-offset);
              if(written<=0)throw new Error("Cleanup backup write failed");offset+=written;
            }
          }
          if(received!==expected)throw new Error("Cleanup backup range truncated");
        }finally{response.Body?.destroy?.();}
      }
      if(count!==object.Size||hash.digest("hex")!==match.slice(1).find(Boolean))throw new Error("Cleanup backup fingerprint mismatch");
      fs.fsyncSync(file);complete=true;
    }finally{fs.closeSync(file);if(!complete)fs.unlinkSync(temporary);}
    fs.renameSync(temporary,target);
  }));
  report.status="backed-up";report.deleted=[];fs.writeFileSync(audit,JSON.stringify(report,null,2));
  await checkChannels();
    for(let offset=0;offset<plan.objects.length;offset+=4) {
      await checkChannels();
      await Promise.all(plan.objects.slice(offset,offset+4).map(async object=>{
        const current=await send(new HeadObjectCommand({Bucket:bucket,Key:object.Key}));
        if(current.ETag!==object.ETag||current.ContentLength!==object.Size)throw new Error("Cleanup target changed; refusing deletion");
        await send(new DeleteObjectCommand({Bucket:bucket,Key:object.Key}));report.deleted.push(object.Key);
      }));
      fs.writeFileSync(audit,JSON.stringify(report,null,2));
    }
    const inventory=await list(bucket);const surviving=new Set(inventory.map(item=>item.Key));
    if(report.deleted.some(key=>surviving.has(key)))throw new Error("Cleanup read-back still contains deleted objects");
    report.afterBytes=inventory.reduce((sum,item)=>sum+item.Size,0);report.reclaimedBytes=total-report.afterBytes;
    report.status="cleaned";report.finishedAt=new Date().toISOString();report.backup=backup;
    fs.writeFileSync(audit,JSON.stringify(report,null,2));return {inventory,report};
  }catch(error){report.status="failed";report.error=error.message;fs.writeFileSync(audit,JSON.stringify(report,null,2));throw error;}
}
export function incomingCatalogRecord(job,incoming) {
  if(!incoming.catalog_sha256)return null;
  const key="catalog/"+incoming.catalog_sha256+".json";
  const object=(job.objects||[]).find(item=>item.key===key);
  if(!object)throw new Error("Incoming catalog is absent from upload job");
  const data=fs.readFileSync(object.path);
  if(data.length!==incoming.catalog_size)throw new Error("Incoming catalog size mismatch");
  return catalogRecord(data,key);
}
