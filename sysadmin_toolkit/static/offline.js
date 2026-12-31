"use strict";
// Browser-local evidence outbox. Each transaction resolves only after commit.
window.InventoryOutbox = (() => {
  let dbPromise;
  function database(){
    if(!dbPromise)dbPromise=new Promise((resolve,reject)=>{
      const r=indexedDB.open("s1ark-inventory-outbox",2);
      r.onupgradeneeded=()=>{const store=!r.result.objectStoreNames.contains("captures")?r.result.createObjectStore("captures",{keyPath:"key"}):r.transaction.objectStore("captures");store.createIndex("owner","owner");};
      r.onsuccess=()=>{r.result.onversionchange=()=>{r.result.close();dbPromise=null;};resolve(r.result);};
      r.onerror=()=>{dbPromise=null;reject(r.error);};
    });
    return dbPromise;
  }
  async function transaction(mode,action){
    const db=await database();
    return new Promise((resolve,reject)=>{
      const tx=db.transaction("captures",mode), request=action(tx.objectStore("captures"));
      tx.oncomplete=()=>resolve(request.result);
      tx.onerror=tx.onabort=()=>reject(tx.error||new Error("Local storage transaction failed"));
    });
  }
  return {
    key:()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join(""),
    save:record=>transaction("readwrite",s=>s.put(record)),
    remove:key=>transaction("readwrite",s=>s.delete(key)),
    list:async owner=>(await transaction("readonly",s=>s.index("owner").getAll(owner))).sort((a,b)=>a.created-b.created)
  };
})();
