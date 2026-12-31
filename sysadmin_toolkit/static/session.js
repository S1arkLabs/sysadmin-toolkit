"use strict";
(() => {
  const channel=typeof BroadcastChannel==="function"?new BroadcastChannel("s1ark-auth-change"):null;
  function changed(){
    channel?.postMessage("changed");
    try{localStorage.setItem("s1ark-auth-change",crypto.randomUUID());}catch(e){}
  }
  function invalidate(){if(window.inventorySessionChanged)window.inventorySessionChanged();}
  if(channel)channel.onmessage=invalidate;
  window.addEventListener("storage",e=>{if(e.key==="s1ark-auth-change")invalidate();});
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  async function post(url,body){
    const res=await fetch(url,{method:"POST",headers:{"X-CSRF-Token":csrf,"Content-Type":"application/json",...(url==="/api/logout"&&document.body.dataset.operator?{"X-Inventory-Operator":encodeURIComponent(document.body.dataset.operator)}:{})},body:JSON.stringify(body)});
    const data=await res.json().catch(()=>({error:"Unexpected response"}));
    if(!res.ok)throw new Error(data.error||"Request failed");
    return data;
  }
  const login=document.getElementById("login-form");
  if(login)login.addEventListener("submit",async e=>{
    e.preventDefault();const button=login.querySelector("button");button.disabled=true;
    const status=document.getElementById("login-status");status.textContent="";
    try{
      const data=await post("/api/login",Object.fromEntries(new FormData(login)));
      login.reset();changed();location.assign(data.redirect);
    }catch(error){status.textContent=error.message;status.classList.add("error");login.elements.password.value="";}
    finally{button.disabled=false;}
  });
  const logout=document.getElementById("logout");
  if(logout)logout.addEventListener("click",async()=>{
    logout.disabled=true;
    try{if(window.inventoryBeforeLogout&&!(await window.inventoryBeforeLogout())){logout.disabled=false;return;}const data=await post("/api/logout",{});changed();location.assign(data.redirect);}
    catch(e){logout.textContent="Retry sign out";logout.disabled=false;}
  });
})();
