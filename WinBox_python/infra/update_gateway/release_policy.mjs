import crypto from "node:crypto";
import {STORAGE_BUDGET,STORAGE_RESERVE} from "./storage_budget.mjs";
export function versionKey(version) {
  const m = /^(\d+(?:\.\d+){1,3})(?:[_-](dev|alpha|beta|rc)(?:[._-]?(\d+))?)?$/.exec(version);
  if (!m || version.length > 64) throw new Error("Invalid WinBox version");
  const n=m[1].split(".").map(Number);
  while(n.length<4)n.push(0);
  return [...n, {dev:0,alpha:1,beta:2,rc:3}[m[2]] ?? 4, Number(m[3] || 0)];
}
export function compareVersions(a,b) {
  const x=versionKey(a),y=versionKey(b);
  for(let i=0;i<x.length;i++)if(x[i]!==y[i])return x[i]>y[i]?1:-1;
  return 0;
}
export function verifyEnvelope(buffer,publicKey) {
  if(buffer.length>65536)throw new Error("Manifest too large");
  const envelope=JSON.parse(buffer.toString("utf8"));
  if(!envelope.payload || !envelope.signature)throw new Error("Unsigned manifest");
  const sorted=Object.fromEntries(Object.keys(envelope.payload).sort().map(k=>[k,envelope.payload[k]]));
  const key=crypto.createPublicKey({key:Buffer.concat([Buffer.from("302a300506032b6570032100","hex"),
    Buffer.from(publicKey,"base64")]),format:"der",type:"spki"});
  if(!crypto.verify(null,Buffer.from(JSON.stringify(sorted)),key,Buffer.from(envelope.signature,"base64")))
    throw new Error("Manifest signature verification failed");
  return envelope.payload;
}
export function checkCapacity(current,added) {
  if(!Number.isSafeInteger(current)||!Number.isSafeInteger(added)||current<0||added<0)
    throw new Error("Invalid storage inventory");
  if(current+added+STORAGE_RESERVE>STORAGE_BUDGET)throw new Error("WinBox storage budget (1 GB) exceeded");
}
export function checkUpgrade(previous,next) {
  const comparison=compareVersions(next.version,previous.version);
  if(comparison<0)throw new Error("Refusing to publish an older version");
  if(comparison===0 && (Number(next.resource_revision||0)<Number(previous.resource_revision||0) ||
     (Number(next.resource_revision||0)===Number(previous.resource_revision||0) && previous.catalog_sha256!==next.catalog_sha256)))
    throw new Error("Resource batch already published with different content");
  if(comparison===0 && previous.sha256!==next.sha256)
    throw new Error("Version already published with different bytes; increment APP_VERSION");
}

// Reuse single-PUT immutable objects only when size and content ETag both match.
// Unknown or multipart ETags always require the full SHA256 read-back path.
export function sameImmutableObject(item, remote, md5) {
  if (!remote || !/^[a-f0-9]{32}$/.test(md5) || !/^[a-f0-9]{64}$/.test(item.sha256)) return false;
  if (item.key !== 'blobs/'+item.sha256+'.z' && item.key !== 'catalog/'+item.sha256+'.json') return false;
  return remote.Key === item.key && Number.isSafeInteger(item.size) && item.size >= 0 &&
    remote.Size === item.size && remote.ETag === '\"'+md5+'\"';
}
