import fs from "node:fs";
import crypto from "node:crypto";
import {fileURLToPath} from "node:url";
import {S3Client, ListObjectsV2Command, HeadObjectCommand, PutObjectCommand, GetObjectCommand, DeleteObjectCommand} from "@aws-sdk/client-s3";
import {NodeHttpHandler} from "@smithy/node-http-handler";
import {HttpsProxyAgent} from "https-proxy-agent";

import {checkCapacity,checkUpgrade,verifyEnvelope,sameImmutableObject} from "./release_policy.mjs";
import {acquireWriterLease,maintainStorage,incomingCatalogRecord} from "./r2_maintenance.mjs";
import {uploadArchive,verifyArchive} from "./archive_transfer.mjs";

import {readRemoteObject} from "./remote_read.mjs";

const required = ["CLOUDFLARE_ACCOUNT_ID", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"];
if (required.some(name => !process.env[name])) throw new Error("R2 credentials are not configured");
if (!/^[a-f0-9]{32}$/.test(process.env.CLOUDFLARE_ACCOUNT_ID)) throw new Error("Invalid account ID");
const proxy = process.env.HTTPS_PROXY || process.env.HTTP_PROXY;
const client = new S3Client({
  region: "auto", endpoint: "https://" + process.env.CLOUDFLARE_ACCOUNT_ID + ".r2.cloudflarestorage.com",
  credentials: {accessKeyId: process.env.AWS_ACCESS_KEY_ID, secretAccessKey: process.env.AWS_SECRET_ACCESS_KEY},
  requestHandler: new NodeHttpHandler({connectionTimeout: 10000, socketTimeout: 120000,
    ...(proxy ? {httpsAgent: new HttpsProxyAgent(proxy)} : {})}),
  maxAttempts: 2,
});
const bucket = "winbox-updates";
const send = (command, options = {}) => client.send(command, {abortSignal: options.abortSignal || AbortSignal.timeout(180000)});
async function bytes(body, limit=65536) {
  const chunks = [];
  let total = 0;
  for await (const chunk of body) {
    total += chunk.length;
    if (total > limit) throw new Error("Remote manifest exceeds size limit");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks, total);
}
async function list(name) {
  let token, objects = [];
  do {
    const result = await send(new ListObjectsV2Command({Bucket: name, ContinuationToken: token}));
    objects.push(...(result.Contents || []));
    if (objects.length > 100000) throw new Error("Storage inventory exceeds safety limit");
    token = result.NextContinuationToken;
  } while (token);
  return objects;
}
function backupFolder() {
  return fileURLToPath(new URL("../../build/app-update-cleanup/"+new Date().toISOString().replace(/[:.]/g,"-")+"-"+crypto.randomUUID()+"/",import.meta.url));
}
async function main() {
  const mode = process.argv[2];
  if (mode === "check") {
    const key = "checks/publisher-" + crypto.randomUUID() + ".txt";
    const payload = Buffer.from("WinBox publisher permission check\n");
    await send(new PutObjectCommand({Bucket:bucket,Key:key,Body:payload,
      ContentLength:payload.length,ContentType:"text/plain",IfNoneMatch:"*"}));
    try {
      const result = await send(new GetObjectCommand({Bucket:bucket,Key:key}));
      if (!(await bytes(result.Body)).equals(payload)) throw new Error("R2 permission check read-back mismatch");
    } finally {
      await send(new DeleteObjectCommand({Bucket:bucket,Key:key}));
    }
    console.log("R2 upload, read-back and temporary-object cleanup verified");
    return;
  }
  if (mode === "status") {
    console.log(JSON.stringify({bucket, objects: (await list(bucket)).map(({Key, Size}) => ({key: Key, size: Size}))}));
    return;
  }
  if (mode === "snapshot") {
    const folder=process.argv[3];
    fs.mkdirSync(folder,{recursive:true});
    for(const name of ["manifest.json","catalog.json"]) {
      const path=folder+"/"+name; if(fs.existsSync(path))fs.unlinkSync(path);
    }
    let result;
    try {result=await send(new GetObjectCommand({Bucket:bucket,Key:"channel/manifest.json"}));}
    catch(error) {if(error.name==="NoSuchKey"){console.log("No previous publication");return;}throw error;}
    const manifest=await bytes(result.Body); fs.writeFileSync(folder+"/manifest.json",manifest);
    const payload=JSON.parse(manifest.toString("utf8")).payload;
    if(payload.catalog_sha256) {
      if(!/^[a-f0-9]{64}$/.test(payload.catalog_sha256))throw new Error("Invalid catalog reference");
      const catalog=await send(new GetObjectCommand({Bucket:bucket,Key:"catalog/"+payload.catalog_sha256+".json"}));
      fs.writeFileSync(folder+"/catalog.json",await bytes(catalog.Body,8*1024*1024));
    }
    console.log("Previous publication snapshot saved for signature verification");return;
  }
  if(mode==="cleanup"||mode==="cleanup-plan") {
    const result=await maintainStorage({send,bucket,list,publicKey:process.argv[3],objects:await list(bucket),
      allEligible:true,dryRun:mode==="cleanup-plan",backupRoot:backupFolder()});
    console.log(JSON.stringify(result.report));return;
  }
  if (mode !== "publish") throw new Error("Expected check, status, snapshot, publish, cleanup-plan or cleanup");
  const job = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
  // An account-wide manual usage check is still needed: R2 allowance is shared.
  let objects = await list(bucket);
  let current = objects.reduce((sum, item) => sum + Number(item.Size || 0), 0);
  const archive = job.archive ? fs.statSync(job.archive) : {size:job.size};
  if(job.archive) {
    const digest=crypto.createHash("sha256");
    for await(const chunk of fs.createReadStream(job.archive))digest.update(chunk);
    if(digest.digest("hex")!==job.sha256 || archive.size!==job.size)throw new Error("Archive changed since verification");
  }
  let existing = objects.find(item => item.Key === job.key);
  let additions=(job.objects||[]).reduce((total,item)=>total+(objects.some(o=>o.Key===item.key)?0:item.size),0);
  const manifests = Buffer.from(fs.readFileSync(job.manifest));
  if (manifests.length > 65536) throw new Error("Manifest exceeds safety limit");
  const incoming = verifyEnvelope(manifests, job.publicKey);
  const envelope = {payload:incoming};
  if (envelope.payload.sha256 !== job.sha256 || envelope.payload.size !== job.size)
    throw new Error("Manifest and archive differ");
  // Validate any active version before upload; never replace an existing archive.
  let previous, previousEtag;
  try {
    const result = await send(new GetObjectCommand({Bucket: bucket, Key: "channel/manifest.json"}));
    previous = await bytes(result.Body);
    previousEtag = result.ETag;
  } catch (error) { if (error.name !== "NoSuchKey") throw error; }
  if (previous) {
    const old = verifyEnvelope(previous, job.publicKey);
    checkUpgrade(old, incoming);
    if(job.base_sha256!==crypto.createHash("sha256").update(previous).digest("hex"))
      throw new Error("Remote publication changed after catalog preparation; prepare again");
  }
  if (!previous && job.base_sha256)throw new Error("Publication baseline disappeared");
  const maintenance=await maintainStorage({send,bucket,list,publicKey:job.publicKey,objects,
    addedBytes:(existing?0:archive.size)+additions,incoming,incomingCatalog:incomingCatalogRecord(job,incoming),
    incomingKeys:[job.key,...(job.objects||[]).map(item=>item.key)],backupRoot:backupFolder()});
  objects=maintenance.inventory;current=objects.reduce((sum,item)=>sum+Number(item.Size||0),0);
  existing=objects.find(item=>item.Key===job.key);
  additions=(job.objects||[]).reduce((total,item)=>total+(objects.some(object=>object.Key===item.key)?0:item.size),0);
  checkCapacity(current,(existing?0:archive.size)+additions);
  if(maintenance.report.status==="cleaned")console.log(JSON.stringify({storageCleanup:maintenance.report}));
  let catalogProof=false;
  const uploadObject=async(item)=> {
    if(!/^(blobs\/[a-f0-9]{64}\.z|catalog\/[a-f0-9]{64}\.json)$/.test(item.key) || !item.key.includes(item.sha256))
      throw new Error("Invalid immutable object key");
    const localHash=crypto.createHash("sha256"), localMd5=crypto.createHash("md5");
    for await(const chunk of fs.createReadStream(item.path)){localHash.update(chunk);localMd5.update(chunk);}
    if(fs.statSync(item.path).size!==item.size || localHash.digest("hex")!==item.sha256)
      throw new Error("Local incremental object changed");
    if(item.key.startsWith("catalog/")) {
      if(item.sha256!==incoming.catalog_sha256 || item.size!==incoming.catalog_size)throw new Error("Unsigned catalog reference");
      catalogProof=true;
    }
    const stored=objects.find(object=>object.Key===item.key);
    if(sameImmutableObject(item,stored,localMd5.digest("hex")))return;
    if(!stored) {
      await send(new PutObjectCommand({Bucket:bucket,Key:item.key,Body:fs.createReadStream(item.path),ContentLength:item.size,
        ContentType:item.key.startsWith("catalog/")?"application/json":"application/octet-stream",
        IfNoneMatch:"*",Metadata:{sha256:item.sha256}}));
    }
    await readRemoteObject(send,{Bucket:bucket,Key:item.key},async remote=>{
      let count=0;const hash=crypto.createHash("sha256");
      for await(const chunk of remote.Body){count+=chunk.length;if(count>item.size)throw new Error("Incremental read exceeds size");hash.update(chunk);}
      if(count!==item.size || hash.digest("hex")!==item.sha256)throw new Error("Incremental upload read-back mismatch");
    },console.log);
  };
  for(let offset=0;offset<(job.objects||[]).length;offset+=4) {
    await Promise.all(job.objects.slice(offset,offset+4).map(uploadObject));
    if(offset%20===0)console.log("Verified incremental objects: "+Math.min(offset+4,job.objects.length)+"/"+job.objects.length);
  }
  if(incoming.catalog_url && !catalogProof)throw new Error("Catalog was not verified before publication");
  if (!existing) {
    if(!job.archive)throw new Error("Resource update requires the existing signed full package");
    await uploadArchive(send,bucket,job,console.log);
  }
  const head = await send(new HeadObjectCommand({Bucket: bucket, Key: job.key}));
  if (head.ContentLength !== job.size || head.Metadata?.sha256 !== job.sha256)
    throw new Error("Remote archive verification failed; active manifest unchanged");
  await verifyArchive(send,bucket,job,console.log);
  // Keep the manifest last, with a condition so concurrent publishers cannot overwrite each other.
  await send(new PutObjectCommand({Bucket: bucket, Key: "channel/manifest.json", Body: manifests,
    ContentType: "application/json", CacheControl: "public, max-age=300",
    ...(previousEtag ? {IfMatch: previousEtag} : {IfNoneMatch: "*"})}));
  if (/^\d+(?:\.\d+){1,3}$/.test(incoming.version)) {
    let stableEtag;
    try {
      const stable=await send(new GetObjectCommand({Bucket:bucket,Key:"channel/stable.json"}));
      const oldStable=verifyEnvelope(await bytes(stable.Body),job.publicKey);
      checkUpgrade(oldStable,incoming);stableEtag=stable.ETag;
    } catch(error) {if(error.name!=="NoSuchKey")throw error;}
    await send(new PutObjectCommand({Bucket:bucket,Key:"channel/stable.json",Body:manifests,
      ContentType:"application/json",CacheControl:"no-store",
      ...(stableEtag ? {IfMatch:stableEtag} : {IfNoneMatch:"*"})}));
  }
  // 新频道确认提交后再执行数量保留，避免上传失败时提前删除现役版。
  const retained=await maintainStorage({send,bucket,list,publicKey:job.publicKey,
    objects:await list(bucket),allEligible:true,backupRoot:backupFolder()});
  if(retained.report.status==="cleaned")console.log(JSON.stringify({storageRetention:retained.report}));
  const finalBytes=retained.inventory.reduce((total,item)=>total+Number(item.Size||0),0);
  console.log(JSON.stringify({status:"published",bytes:archive.size,storageBytes:finalBytes}));
}
try {
  if(["publish","cleanup"].includes(process.argv[2])) {
    const release=await acquireWriterLease(send,bucket);
    try {await main();}finally{await release();}
  }else await main();
} catch (error) {
  console.error(error.name + ": " + (error.message || "R2 publication failed"));
  process.exitCode = 1;
} finally { client.destroy(); }
