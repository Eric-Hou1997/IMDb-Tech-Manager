import {fileURLToPath} from 'node:url';
import test,{after} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {createServer} from 'vite';
import vue from '@vitejs/plugin-vue';
import {createRenderer,reactive,ssrContextKey} from 'vue';
const server=await createServer({configFile:false,root:fileURLToPath(new URL('..',import.meta.url)),plugins:[{
 name:'cache-native-fixture',enforce:'pre',
 resolveId(id){if(id==='virtual:cache-native')return '\0cache-native';},
 load(id){if(id==='\0cache-native')return 'let handler;export const setHandler=value=>handler=value;export const invoke=(...args)=>handler(...args);export const listen=async()=>()=>{};';},
 transform(code,id){if(id.endsWith('/CacheSettings.vue')||id.endsWith('/original-dialogs.ts'))return code.replaceAll('@tauri-apps/api/core','virtual:cache-native').replaceAll('@tauri-apps/api/event','virtual:cache-native');},
},vue()],server:{middlewareMode:true,watch:null,hmr:false,ws:false},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
after(()=>server.close());
const native=await server.ssrLoadModule('virtual:cache-native');
const Panel=(await server.ssrLoadModule('/src/CacheSettings.vue')).default;
const cache=()=>({settings:{revision:0,limit_mb:2048},state:'ready',used_bytes:0,raw_count:1,parsed_count:1,last_cleanup:'2026-10-04',error:null});
function mount(locale='zh-CN'){
 let state:any;const language=reactive({snapshot:{locale}});
 const renderer=createRenderer({patchProp(){},insert(){},remove(){},createElement:()=>({}),createText:()=>({}),createComment:()=>({}),setText(){},setElementText(){},parentNode:()=>null,nextSibling:()=>null});
 const app=renderer.createApp({setup(){state=Panel.setup({}, {emit(){},expose(){}});return()=>null;}});
 app.provide('itm-baseline-language',language);app.provide(ssrContextKey,{modules:new Set()});app.mount({});return {language,get state(){return state;},dispose:()=>app.unmount()};
}
const settled=()=>new Promise<void>(resolve=>setImmediate(resolve));
test('cache usage uses original decimal MB/KB and locale-specific grouping',async()=>{
 native.setHandler(async()=>cache());const page=mount();
 try{
  await settled();assert.equal(page.state.usage.value,'已整理 · 0.0 MB / 2,048 MB · 原始页面 1 · 解析结果 1');
  const original=await readFile(new URL('../../macos/web/index.html',import.meta.url),'utf8');
  const format=original.split('\n').find(line=>line.startsWith('function formatCacheBytes('));assert.ok(format);
  for(const locale of ['zh-CN','en-US','fr-FR','ru-RU','ja-JP','es-ES','th-TH']){
   page.language.snapshot.locale=locale;
   for(const bytes of [0,1,1023,1024,104857,104858,1048576,104857600])assert.equal(page.state.size(bytes),vm.runInNewContext(format+';formatCacheBytes('+bytes+')',{uiLanguage:locale}));
  }
  page.state.status.value={...cache(),state:'unverified',last_cleanup:null};assert.equal(page.state.usage.value,'尚未完成统计 · 用量尚未完成统计');
 }finally{page.dispose();}
});
test('cache clearing requires native confirmation; cancel, duplicate click and disposed reply never clear',async()=>{
 let confirm!:(value:string|null)=>void,clears=0,dialogs=0;
 native.setHandler(async(command:string,args:any)=>{if(command==='imdb_cache_status')return cache();if(command==='native_dialog'){dialogs++;assert.equal(args.defaultValue,null);assert.match(args.message,/不会删除 NFO、AI 缓存/);return new Promise(r=>confirm=r);}assert.equal(command,'maintain_imdb_cache');assert.equal(args.request.clear,true);clears++;return cache();});
 const page=mount();await settled();
 try{
  const cancel=page.state.clearCache();await page.state.clearCache();assert.equal(dialogs,1);confirm(null);await cancel;assert.equal(clears,0);
  const accepted=page.state.clearCache();confirm('');await accepted;assert.equal(clears,1);
  const late=page.state.clearCache();page.dispose();confirm('');await late;assert.equal(clears,1);
 }finally{page.dispose();}
});
