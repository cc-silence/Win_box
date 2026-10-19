import crypto from "node:crypto";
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
  if(current+added+65536>1024**3)throw new Error("WinBox storage budget (1 GiB) exceeded");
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
