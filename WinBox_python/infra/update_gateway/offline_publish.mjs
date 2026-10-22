import fs from "node:fs";
import crypto from "node:crypto";
import {S3Client, GetObjectCommand, HeadObjectCommand, PutObjectCommand, ListObjectsV2Command} from "@aws-sdk/client-s3";
import {NodeHttpHandler} from "@smithy/node-http-handler";
import {HttpsProxyAgent} from "https-proxy-agent";
import {verifyEnvelope, checkCapacity} from "./release_policy.mjs";

const required=["CLOUDFLARE_ACCOUNT_ID","AWS_ACCESS_KEY_ID","AWS_SECRET_ACCESS_KEY"];
if(required.some(k=>!process.env[k])) throw new Error("R2 publisher credentials are missing");
if(!/^[a-f0-9]{32}$/.test(process.env.CLOUDFLARE_ACCOUNT_ID)) throw new Error("Invalid R2 account");
const proxy=process.env.HTTPS_PROXY||process.env.HTTP_PROXY;
const client=new S3Client({region:"auto",
 endpoint:"https://"+process.env.CLOUDFLARE_ACCOUNT_ID+".r2.cloudflarestorage.com",
 credentials:{accessKeyId:process.env.AWS_ACCESS_KEY_ID,secretAccessKey:process.env.AWS_SECRET_ACCESS_KEY},
 requestHandler:new NodeHttpHandler({connectionTimeout:10000,socketTimeout:120000,
 ...(proxy?{httpsAgent:new HttpsProxyAgent(proxy)}:{})}),maxAttempts:2});
const bucket="winbox-updates";
const send=command=>client.send(command,{abortSignal:AbortSignal.timeout(240000)});
const digest=data=>crypto.createHash("sha256").update(data).digest("hex");
async function read(result,limit=65536) {
 const chunks=[];let size=0;
 for await(const chunk of result.Body){size+=chunk.length;if(size>limit)throw new Error("Remote object exceeds limit");chunks.push(chunk);}
 return Buffer.concat(chunks,size);
}
async function getOptional(key) {
 try {const r=await send(new GetObjectCommand({Bucket:bucket,Key:key}));return {bytes:await read(r),etag:r.ETag};}
 catch(e){if(e.name==="NoSuchKey"||e.$metadata?.httpStatusCode===404)return null;throw e;}
}
async function main() {
 const job=JSON.parse(fs.readFileSync(process.argv[2],"utf8"));
 const manifest=fs.readFileSync(job.manifest);
 const p=verifyEnvelope(manifest,job.publicKey);
 const kind = {"openwrt-common-offline":"common","openwrt-capture-offline":"capture"}[p.purpose];
 if(!kind||p.product!=="WinBox"||p.sha256!==job.sha256||p.size!==job.size)throw new Error("Invalid offline publication");
 const namespace="openwrt-"+kind;
 const prefix="WinBox_OpenWrt_"+kind[0].toUpperCase()+kind.slice(1)+"_Offline_";
 if(!p.filename.startsWith(prefix)||!/^WinBox_OpenWrt_(Common|Capture)_Offline_[0-9A-Za-z_-]+\.zip$/.test(p.filename))throw new Error("Unexpected offline filename");
 const channel="channel/"+namespace+".json";
 const key="offline/"+namespace+"/files/"+p.sha256+"/"+p.filename;
 const immutable="offline/"+namespace+"/manifests/"+p.sha256+".json";
 if(job.key!==key)throw new Error("Invalid content-addressed object key");
 const local=crypto.createHash("sha256");for await(const chunk of fs.createReadStream(job.archive))local.update(chunk);
 if(local.digest("hex")!==p.sha256||fs.statSync(job.archive).size!==p.size)throw new Error("Local archive changed");
 const previous=await getOptional(channel);
 if(previous) {const old=verifyEnvelope(previous.bytes,job.publicKey);if(old.purpose!==p.purpose)throw new Error("Unexpected offline channel purpose");}
 let total=0,exists=false,token;
 do {const r=await send(new ListObjectsV2Command({Bucket:bucket,ContinuationToken:token}));
 for(const item of r.Contents||[]){total+=Number(item.Size||0);if(item.Key===key)exists=true;}
 token=r.NextContinuationToken;}while(token);
 checkCapacity(total,exists?0:p.size+manifest.length*2);
 if(!exists) {
  console.log("Uploading verified offline ZIP ("+p.size+" bytes)");
  await send(new PutObjectCommand({Bucket:bucket,Key:key,Body:fs.createReadStream(job.archive),
   ContentLength:p.size,ContentType:"application/zip",IfNoneMatch:"*",Metadata:{sha256:p.sha256}}));
 }
 const remote=await send(new GetObjectCommand({Bucket:bucket,Key:key}));
 const remoteHash=crypto.createHash("sha256");let count=0;
 for await(const chunk of remote.Body){count+=chunk.length;if(count>p.size)throw new Error("Remote archive too large");remoteHash.update(chunk);}
 if(count!==p.size||remoteHash.digest("hex")!==p.sha256)throw new Error("Remote archive fingerprint mismatch");
 console.log("R2 archive read-back fingerprint verified");
 const oldManifest=await getOptional(immutable);
 if(oldManifest) {if(!oldManifest.bytes.equals(manifest))throw new Error("Immutable resource manifest already differs");}
 else await send(new PutObjectCommand({Bucket:bucket,Key:immutable,Body:manifest,ContentLength:manifest.length,
  ContentType:"application/json",IfNoneMatch:"*"}));
 if(previous?.bytes.equals(manifest)){console.log("Offline channel already points to this verified bundle");return;}
 await send(new PutObjectCommand({Bucket:bucket,Key:channel,Body:manifest,
  ContentLength:manifest.length,ContentType:"application/json",
  ...(previous?{IfMatch:previous.etag}:{IfNoneMatch:"*"})}));
 const current=await getOptional(channel);
 if(!current||!current.bytes.equals(manifest))throw new Error("Offline channel read-back mismatch");
 console.log("Independent offline resource channel published; application update channel untouched");
}
main().catch(error=>{console.error(error.message);process.exitCode=1;});
