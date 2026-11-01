// Retain one alpha and two stable versions; preserve shared and unknown objects.
import {compareVersions,versionKey} from "./release_policy.mjs";
import {STORAGE_BUDGET,STORAGE_RESERVE} from "./storage_budget.mjs";
export {STORAGE_BUDGET,STORAGE_RESERVE};
export function alphaVersion(version) {return versionKey(version)[4] === 1;}
export function stableVersion(version) {return versionKey(version)[4] === 4;}
export function archiveVersion(key) {
  const match=/^files\/[a-f0-9]{64}\/WinBox_v([0-9A-Za-z_.-]+)_\d{8}_\d{4}\.zip$/.exec(key);
  if(!match)return null;
  try {versionKey(match[1]);return match[1];}catch{return null;}
}
export function planReleaseCleanup({objects,catalogs,protectedKeys=[],protectedVersions=[],addedBytes=0,
    allEligible=false}) {
  if(!Number.isSafeInteger(addedBytes)||addedBytes<0)throw new Error("Invalid additional storage");
  const inventory=new Map();let beforeBytes=0;
  for(const object of objects) {
    if(typeof object.Key!=="string" || inventory.has(object.Key) || !Number.isSafeInteger(object.Size) || object.Size<0)
      throw new Error("Invalid storage inventory");
    inventory.set(object.Key,object);beforeBytes+=object.Size;
  }
  const groups=new Map(),references=new Map(),protectedSet=new Set(protectedKeys);
  const group=version=>{
    if(!groups.has(version))groups.set(version,{version,keys:[],catalogs:[]});
    return groups.get(version);
  };
  for(const catalog of catalogs) {
    if(!inventory.has(catalog.key))throw new Error("Catalog absent from inventory");
    versionKey(catalog.version);
    for(const key of new Set(catalog.blobs))references.set(key,(references.get(key)||0)+1);
    if(alphaVersion(catalog.version)||stableVersion(catalog.version)) {
      const item=group(catalog.version);item.keys.push(catalog.key);item.catalogs.push(catalog);
    }
  }
  for(const object of objects) {
    const version=archiveVersion(object.Key);
    if(version&&(alphaVersion(version)||stableVersion(version))) {
      const item=group(version);item.keys.push(object.Key);
    }
  }
  const versions=[...groups.keys()].sort(compareVersions);
  const keep=new Set([...protectedVersions,
    ...versions.filter(alphaVersion).slice(-1),...versions.filter(stableVersion).slice(-2)]);
  const selected=new Map(),removedVersions=[];
  const add=key=>{
    if(!protectedSet.has(key)&&inventory.has(key)&&!selected.has(key))selected.set(key,inventory.get(key));
  };
  let afterBytes=beforeBytes;
  for(const version of versions) {
    if(!allEligible&&afterBytes+addedBytes+STORAGE_RESERVE<=STORAGE_BUDGET)break;
    const item=groups.get(version);
    if(keep.has(version)||item.keys.some(key=>protectedSet.has(key)))continue;
    removedVersions.push(version);
    for(const key of item.keys)add(key);
    for(const catalog of item.catalogs)for(const key of new Set(catalog.blobs)) {
      const remaining=references.get(key)-1;references.set(key,remaining);
      if(remaining===0)add(key);
    }
    afterBytes=beforeBytes-[...selected.values()].reduce((sum,item)=>sum+item.Size,0);
  }
  return {beforeBytes,afterBytes,addedBytes,budgetBytes:STORAGE_BUDGET,retention:{alpha:1,stable:2},
    fits:afterBytes+addedBytes+STORAGE_RESERVE<=STORAGE_BUDGET,
    protectedVersions:[...keep],removedVersions,objects:[...selected.values()],
    reclaimedBytes:beforeBytes-afterBytes};
}
