import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import {checkCapacity,checkUpgrade,compareVersions,verifyEnvelope,sameImmutableObject} from "./release_policy.mjs";
test("capacity and version guards",()=>{
  checkCapacity(100,100);
  assert.throws(()=>checkCapacity(1024**3,1),/budget/);
  assert.throws(()=>checkCapacity(-1,1),/Invalid/);
  checkUpgrade({version:"2.0.8_alpha",sha256:"a"},{version:"2.0.9_alpha",sha256:"b"});
  assert.throws(()=>checkUpgrade({version:"2.0.8",sha256:"a"},{version:"2.0.8_alpha",sha256:"b"}),/older/);
  assert.throws(()=>checkUpgrade({version:"2.0.8",sha256:"a"},{version:"2.0.8",sha256:"b"}),/different/);
  assert.equal(compareVersions("2.0.10_beta2","2.0.9"),1);
});
test("signed metadata detects changed bytes",()=>{
  const {publicKey,privateKey}=crypto.generateKeyPairSync("ed25519");
  const pub=publicKey.export({format:"der",type:"spki"}).subarray(-32).toString("base64");
  const payload={notes:"signed",version:"2.0.8_alpha"};
  const signature=crypto.sign(null,Buffer.from(JSON.stringify(payload)),privateKey).toString("base64");
  assert.equal(verifyEnvelope(Buffer.from(JSON.stringify({payload,signature})),pub).notes,"signed");
  payload.notes="changed";
  assert.throws(()=>verifyEnvelope(Buffer.from(JSON.stringify({payload,signature})),pub),/signature/);
});

test("script batches advance without replacing the program archive",()=>{
  const old={version:"2.0.9_alpha",sha256:"a".repeat(64),catalog_sha256:"b".repeat(64),resource_revision:0};
  const next={...old,resource_revision:1,catalog_sha256:"c".repeat(64)};
  assert.doesNotThrow(()=>checkUpgrade(old,next));
  assert.throws(()=>checkUpgrade(next,old));
  assert.throws(()=>checkUpgrade(old,{...next,resource_revision:0}));
});

test("immutable reuse requires exact key, size and single-part content identity",()=>{
  const data=Buffer.from("verified immutable object"),sha256=crypto.createHash("sha256").update(data).digest("hex");
  const md5=crypto.createHash("md5").update(data).digest("hex");
  const item={key:"blobs/"+sha256+".z",sha256,size:data.length};
  const remote={Key:item.key,Size:data.length,ETag:'"'+md5+'"'};
  assert.equal(sameImmutableObject(item,remote,md5),true);
  assert.equal(sameImmutableObject(item,{...remote,Size:remote.Size+1},md5),false);
  assert.equal(sameImmutableObject(item,{...remote,ETag:'"'+md5+'-2"'},md5),false);
  assert.equal(sameImmutableObject(item,{...remote,ETag:'"'+'0'.repeat(32)+'"'},md5),false);
  assert.equal(sameImmutableObject({...item,key:"unknown/"+sha256},remote,md5),false);
  assert.equal(sameImmutableObject(item,undefined,md5),false);
});
