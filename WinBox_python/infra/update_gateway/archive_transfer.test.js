import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import {Readable} from "node:stream";
import {uploadArchive,verifyArchive,PART_BYTES,VERIFY_BYTES} from "./archive_transfer.mjs";
async function fixture(t) {
  const root=await fs.mkdtemp(path.join(os.tmpdir(),"winbox-archive-transfer-"));
  t.after(async()=>{assert(path.resolve(root).startsWith(path.resolve(os.tmpdir())+path.sep+"winbox-archive-transfer-"));await fs.rm(root,{recursive:true});});
  const data=Buffer.alloc(PART_BYTES*3+37,23),archive=path.join(root,"archive.zip");
  await fs.writeFile(archive,data);
  return {data,job:{archive,key:"files/hash/archive.zip",size:data.length,sha256:crypto.createHash("sha256").update(data).digest("hex")}};
}
function store(data,options={}) {
  const calls=[],parts=new Map();let active=0,peak=0,committed=false;
  const send=async command=>{
    const name=command.constructor.name,input=command.input;calls.push({name,input});
    if(name==="CreateMultipartUploadCommand")return {UploadId:"own-upload"};
    if(name==="UploadPartCommand") {
      active++;peak=Math.max(peak,active);
      try {
        await new Promise(resolve=>setTimeout(resolve,2));
        if(options.failPart===input.PartNumber)throw new Error("part failed");
        assert(Buffer.isBuffer(input.Body));assert.equal(input.ContentLength,input.Body.length);
        assert.equal(input.ContentMD5,crypto.createHash("md5").update(input.Body).digest("base64"));
        parts.set(input.PartNumber,input.Body);return {ETag:"etag-"+input.PartNumber};
      }finally{active--;}
    }
    if(name==="HeadObjectCommand") {
      if(options.existing)return {};
      throw Object.assign(new Error("absent"),{name:"NotFound"});
    }
    if(name==="CompleteMultipartUploadCommand") {
      const ordered=input.MultipartUpload.Parts;
      assert.deepEqual(ordered.map(x=>x.PartNumber),[1,2,3,4]);
      assert(Buffer.concat(ordered.map(x=>parts.get(x.PartNumber))).equals(data));
      committed=true;return {};
    }
    if(name==="AbortMultipartUploadCommand") {assert.equal(active,0);assert.equal(input.UploadId,"own-upload");return {};}
    if(name==="GetObjectCommand") {
      const [,a,b]=/^bytes=(\d+)-(\d+)$/.exec(input.Range),start=Number(a),end=Number(b);
      let chunk=Buffer.from(data.subarray(start,end+1));
      if(options.corrupt&&start===0)chunk[0]^=1;
      if(options.truncated)chunk=chunk.subarray(0,chunk.length-1);
      return {ContentRange:options.badRange?"bytes 0-1/2":"bytes "+start+"-"+end+"/"+data.length,
        ContentLength:end-start+1,Body:Readable.from([chunk])};
    }
    throw new Error("Unexpected command "+name);
  };
  return {send,calls,get peak(){return peak;},get committed(){return committed;}};
}
test("multipart transfer is bounded and preserves exact bytes and metadata",async t=>{
  const {job,data}=await fixture(t),remote=store(data),progress=[];
  await uploadArchive(remote.send,"bucket",job,line=>progress.push(line));
  assert(remote.committed);assert(remote.peak<=3);
  const begin=remote.calls.find(c=>c.name==="CreateMultipartUploadCommand").input;
  assert.deepEqual(begin.Metadata,{sha256:job.sha256});assert.equal(begin.ContentType,"application/zip");
  assert.equal(remote.calls.filter(c=>c.name==="AbortMultipartUploadCommand").length,0);
  await verifyArchive(remote.send,"bucket",job);
  assert.equal(remote.calls.filter(c=>c.name==="GetObjectCommand").length,Math.ceil(job.size/VERIFY_BYTES));assert.equal(progress.length,2);
});
test("failed part drains outstanding requests before abort",async t=>{
  const {job,data}=await fixture(t),remote=store(data,{failPart:2});
  await assert.rejects(uploadArchive(remote.send,"bucket",job),/part failed/);
  assert(!remote.committed);assert.equal(remote.calls.filter(c=>c.name==="AbortMultipartUploadCommand").length,1);
});
test("committed object appearing during transfer cannot be overwritten",async t=>{
  const {job,data}=await fixture(t),remote=store(data,{existing:true});
  await assert.rejects(uploadArchive(remote.send,"bucket",job),/refusing to overwrite/);
  assert(!remote.committed);assert.equal(remote.calls.filter(c=>c.name==="AbortMultipartUploadCommand").length,1);
});
test("local size change fails before creating a remote upload",async t=>{
  const {job,data}=await fixture(t),remote=store(data);
  await assert.rejects(uploadArchive(remote.send,"bucket",{...job,size:1}),/size changed/);assert.equal(remote.calls.length,0);
});
for(const [option,message] of [["badRange",/range mismatch/],["truncated",/truncated/],["corrupt",/SHA256 mismatch/]]) {
  test("range verification rejects "+option,async t=>{
    const {job,data}=await fixture(t),remote=store(data,{[option]:true});
    await assert.rejects(verifyArchive(remote.send,"bucket",job),message);
  });
}

test("interrupted range retries without hashing partial bytes twice",async t=>{
  const {job,data}=await fixture(t),remote=store(data);let reads=0,destroyed=false;const progress=[];
  const send=async command=>{
    reads++;
    if(reads===1) {
      const body=Readable.from((async function*(){yield data.subarray(0,123);throw Object.assign(new Error("aborted"),{code:"ECONNRESET"});})());
      body.on("close",()=>{destroyed=true;});
      return {ContentRange:"bytes 0-"+(VERIFY_BYTES-1)+"/"+job.size,ContentLength:VERIFY_BYTES,Body:body};
    }
    return remote.send(command);
  };
  await verifyArchive(send,"bucket",job,line=>progress.push(line));
  assert.equal(reads,Math.ceil(job.size/VERIFY_BYTES)+1);assert(destroyed);assert.equal(progress.filter(x=>x.startsWith("Interrupted")).length,1);
});
test("transport retries are bounded and corrupt content is never retried",async t=>{
  const {job,data}=await fixture(t);let calls=0;
  await assert.rejects(verifyArchive(async()=>{calls++;throw Object.assign(new Error("reset"),{code:"ECONNRESET"});},"bucket",job),/reset/);
  assert.equal(calls,9);
  const remote=store(data,{badRange:true});
  await assert.rejects(verifyArchive(remote.send,"bucket",job),/range mismatch/);
  assert.equal(remote.calls.length,3);
});

test("parallel verification hashes file order and drains failed batches",async t=>{
  const {job,data}=await fixture(t);
  for(let start=0;start<data.length;start+=VERIFY_BYTES)data.fill(Math.floor(start/VERIFY_BYTES),start,Math.min(start+VERIFY_BYTES,data.length));
  job.sha256=crypto.createHash("sha256").update(data).digest("hex");
  const remote=store(data);let active=0,peak=0;
  const send=async command=>{
    active++;peak=Math.max(peak,active);
    try {const start=Number(command.input.Range.match(/bytes=(\d+)/)[1]);await new Promise(resolve=>setTimeout(resolve,start===0?15:1));return await remote.send(command);}
    finally {active--;}
  };
  await verifyArchive(send,"bucket",job);assert.equal(peak,3);assert.equal(active,0);
  active=0;
  await assert.rejects(verifyArchive(async command=>{
    active++;
    try {await new Promise(resolve=>setTimeout(resolve,2));throw new Error("invalid body");}
    finally {active--;}
  },"bucket",job),/invalid body/);
  assert.equal(active,0);
});
