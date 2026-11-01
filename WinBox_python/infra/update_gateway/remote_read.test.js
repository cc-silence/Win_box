import test from "node:test";
import assert from "node:assert/strict";
import {Readable} from "node:stream";
import {readRemoteObject} from "./remote_read.mjs";

test("never-settling transport reaches a bounded failure instead of exit 13",async()=>{
  const signals=[],messages=[];
  await assert.rejects(readRemoteObject(async(_,options)=>{signals.push(options.abortSignal);return new Promise(()=>{});},{},()=>{},message=>messages.push(message),5),/deadline exceeded/);
  assert.equal(signals.length,3);assert(signals.every(signal=>signal.aborted));assert.equal(messages.length,2);
});
test("stalled response bodies are destroyed on each deadline",async()=>{
  const bodies=[];
  await assert.rejects(readRemoteObject(async()=>{
    const Body=new Readable({read(){}});bodies.push(Body);return {Body};
  },{},async remote=>{for await(const chunk of remote.Body){}},()=>{},5),/deadline exceeded/);
  assert.equal(bodies.length,3);assert(bodies.every(body=>body.destroyed));
});
test("validation failures are not retried",async()=>{
  let calls=0;const Body=Readable.from([Buffer.from("data")]);
  await assert.rejects(readRemoteObject(async()=>{calls++;return {Body};},{},async()=>{throw new Error("invalid content");},()=>{},50),/invalid content/);
  assert.equal(calls,1);assert(Body.destroyed);
});
