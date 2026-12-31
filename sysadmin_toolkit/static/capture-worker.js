"use strict";
// Network-first navigation only. No caches, access tokens, photos or private HTML.
self.addEventListener("install",event=>event.waitUntil(self.skipWaiting()));
self.addEventListener("activate",event=>event.waitUntil(self.clients.claim()));
self.addEventListener("fetch",event=>{
  const url=new URL(event.request.url);
  if(event.request.mode!=="navigate"||event.request.method!=="GET"||
     url.origin!==self.location.origin||url.pathname!=="/capture")return;
  event.respondWith(fetch(event.request).catch(()=>new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Inventory offline</title><main><h1>Offline / Нет связи</h1><p>Saved captures remain on this device. Reconnect and sign in to continue.</p><p lang="ru">Сохранённые записи остаются на устройстве. Восстановите связь и войдите в свой аккаунт.</p><p><a href="/capture">Retry / Повторить</a></p></main></html>',
    {status:503,headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; base-uri 'none'; frame-ancestors 'none'","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"}}
  )));
});
