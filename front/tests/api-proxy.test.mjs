import assert from 'node:assert/strict';
import {afterEach, beforeEach, test} from 'node:test';
import {GET, POST, PUT, DELETE} from '../src/app/api/[...path]/route.ts';

const originalFetch=globalThis.fetch;
const originalError=console.error;
const originalBackend=process.env.BACKEND_URL;
const context={params:Promise.resolve({path:['config']})};
function request(method='GET',signal){
 const value=new Request('http://frontend.test/api/config?team_id=db',{method,signal,headers:{cookie:'sessionid=test-token'},...(method==='POST'||method==='PUT'?{body:'payload'}:{})});
 Object.defineProperty(value,'nextUrl',{value:new URL(value.url)});
 return value;
}
const disconnected=(code='ECONNRESET')=>new TypeError('fetch failed',{cause:Object.assign(new Error('connection interrupted'),{code})});
beforeEach(()=>{process.env.BACKEND_URL='http://backend.test:8080';console.error=()=>{};});
afterEach(()=>{globalThis.fetch=originalFetch;console.error=originalError;if(originalBackend===undefined)delete process.env.BACKEND_URL;else process.env.BACKEND_URL=originalBackend;});

test('one transient read connection failure recovers without surfacing a 502',async()=>{
 for(const code of ['ECONNRESET','ECONNREFUSED','EPIPE','EAI_AGAIN','UND_ERR_SOCKET']){
  let calls=0;
  globalThis.fetch=async(url,options)=>{
   assert.equal(String(url),'http://backend.test:8080/api/config?team_id=db');
   assert.equal(options.headers.get('cookie'),'sessionid=test-token');
   if(++calls===1)throw disconnected(code);
   return Response.json({ok:true});
  };
  const response=await GET(request(),context);
  assert.equal(response.status,200,code);
  assert.deepEqual(await response.json(),{ok:true});
  assert.equal(calls,2);
 }
});

test('a persistent transport failure remains visible after one retry',async()=>{
 let calls=0;globalThis.fetch=async()=>{calls++;throw disconnected();};
 const response=await GET(request(),context);
 assert.equal(response.status,502);assert.equal(calls,2);
 assert.match((await response.json()).detail,/ارتباط با سرویس/);
});

test('write requests are never repeated after a connection failure',async()=>{
 for(const [method,handler] of [['POST',POST],['PUT',PUT],['DELETE',DELETE]]){
  let calls=0;globalThis.fetch=async()=>{calls++;throw disconnected();};
  assert.equal((await handler(request(method),context)).status,502);assert.equal(calls,1,method);
 }
});

test('application errors and timeouts are not retried',async()=>{
 let calls=0;globalThis.fetch=async()=>{calls++;return Response.json({detail:'unavailable'},{status:503});};
 assert.equal((await GET(request(),context)).status,503);assert.equal(calls,1);
 calls=0;globalThis.fetch=async()=>{calls++;throw new DOMException('deadline exceeded','TimeoutError');};
 assert.equal((await GET(request(),context)).status,504);assert.equal(calls,1);
 calls=0;globalThis.fetch=async()=>{calls++;throw new TypeError('invalid request');};
 assert.equal((await GET(request(),context)).status,502);assert.equal(calls,1);
});

test('cancelled navigation aborts the upstream request without logging an outage',async()=>{
 const controller=new AbortController();let logged=0;let calls=0;console.error=()=>logged++;
 globalThis.fetch=async(_url,options)=>{calls++;controller.abort();options.signal.throwIfAborted();return Response.json({ok:true});};
 const response=await GET(request('GET',controller.signal),context);
 assert.equal(response.status,499);assert.equal(calls,1);assert.equal(logged,0);
});

test('HEAD requests do not send a body to the backend',async()=>{
 globalThis.fetch=async(_url,options)=>{
  if(options.body!==undefined)throw new TypeError('Request with GET/HEAD method cannot have body.');
  assert.equal(options.method,'HEAD');
  return new Response(null,{headers:{'content-type':'application/json'}});
 };
 assert.equal((await GET(request('HEAD'),context)).status,200);
});

test('notification reads and acknowledgments reach the backend through the allowlist',async()=>{
 for(const [method,handler] of [['GET',GET],['POST',POST]]){
  const payload=JSON.stringify({through_event_id:12,reminder_day:'1405-08-10'});
  const incoming=new Request('http://frontend.test/api/notifications',{method,headers:{cookie:'sessionid=team-token','content-type':'application/json'},...(method==='POST'?{body:payload}:{})});
  Object.defineProperty(incoming,'nextUrl',{value:new URL(incoming.url)});
  let calls=0;
  globalThis.fetch=async(url,options)=>{
   calls++;
   assert.equal(String(url),'http://backend.test:8080/api/notifications');
   assert.equal(options.method,method);
   assert.equal(options.headers.get('cookie'),'sessionid=team-token');
   if(method==='POST'){
    assert.equal(new TextDecoder().decode(options.body),payload);
    return new Response(null,{status:204});
   }
   return Response.json({items:[],unread_count:0},{headers:{'cache-control':'no-store, private'}});
  };
  const response=await handler(incoming,{params:Promise.resolve({path:['notifications']})});
  assert.equal(response.status,method==='GET'?200:204);
  assert.equal(calls,1);
  if(method==='GET')assert.equal(response.headers.get('cache-control'),'no-store, private');
 }
});

test('allowing the inbox does not expose unlisted backend routes',async()=>{
 globalThis.fetch=async()=>{assert.fail('unknown route must not reach backend')};
 assert.equal((await GET(request(),{params:Promise.resolve({path:['notifications','private']})})).status,404);
});

test('private reminder APIs forward the existing session and preserve permission errors',async()=>{
 for(const [method,handler,path] of [['GET',GET,'notif'],['POST',POST,'notif/test']]){
  const incoming=new Request(`http://frontend.test/api/${path}`,{method,headers:{cookie:'sessionid=existing-session','content-type':'application/json'},...(method==='POST'?{body:JSON.stringify({email:'user@example.test'})}:{})});
  Object.defineProperty(incoming,'nextUrl',{value:new URL(incoming.url)});
  globalThis.fetch=async(url,options)=>{
   assert.equal(String(url),`http://backend.test:8080/api/${path}`);
   assert.equal(options.headers.get('cookie'),'sessionid=existing-session');
   return Response.json({detail:'sysadmin only'},{status:403});
  };
  const response=await handler(incoming,{params:Promise.resolve({path:path.split('/')})});
  assert.equal(response.status,403);
 }
});


test('login forwards the CSRF token and returns both session and CSRF cookies', async () => {
 const incoming=new Request('http://frontend.test/api/auth/session',{
  method:'POST',headers:{host:'frontend.test',origin:'http://frontend.test','x-csrftoken':'original',cookie:'csrftoken=original'},
 });
 Object.defineProperty(incoming,'nextUrl',{value:new URL(incoming.url)});
 globalThis.fetch=async(url,{headers})=>{
  assert.equal(String(url),'http://backend.test:8080/api/auth/session');
  assert.equal(headers.get('x-forwarded-host'),'frontend.test');
  assert.equal(headers.get('origin'),'http://frontend.test');
  assert.equal(headers.get('x-csrftoken'),'original');
  assert.equal(headers.get('cookie'),'csrftoken=original');
  return Response.json({authenticated:true},{headers:[
   ['set-cookie','sessionid=login; HttpOnly'],['set-cookie','csrftoken=rotated'],
  ]});
 };
 const response=await POST(incoming,{params:Promise.resolve({path:['auth','session']})});
 assert.deepEqual(response.headers.getSetCookie(),['sessionid=login; HttpOnly','csrftoken=rotated']);
});
