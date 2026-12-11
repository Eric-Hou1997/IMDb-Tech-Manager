<script setup lang="ts">
import {computed,inject,onMounted,onUnmounted,ref,watch} from 'vue';
import {invoke} from '@tauri-apps/api/core';
import {listen,type UnlistenFn} from '@tauri-apps/api/event';
import type {CacheRequest,CacheStatus} from './contracts';
import {originalConfirm} from './original-dialogs';
import {languageKey,type Languages} from './baseline-language';
const languages=inject<Languages|null>(languageKey,null);
const emit=defineEmits<{modal:[open:boolean];busy:[value:boolean];dirty:[value:boolean]}>();
let off:UnlistenFn|undefined;
const listenerError=ref('');
const conflict=ref(false);
const status=ref<CacheStatus|null>(null),limit=ref(2048),busy=ref(false),error=ref(''),confirming=ref(false);
let disposed=false,pending:CacheRequest|null=null;
const changed=computed(()=>status.value&&limit.value!==status.value.settings.limit_mb);
const labels:Record<string,string>={ready:'已整理',requested:'等待整理',running:'正在整理',busy:'部分缓存正在使用','over-limit':'仍超出上限',failed:'整理失败',unverified:'尚未完成统计'};
function size(value:number){const bytes=Math.max(0,Number(value)||0),mb=bytes/1048576;if(mb<.1&&bytes)return `${Math.ceil(bytes/1024)} KB`;return `${mb.toLocaleString(languages?.snapshot.locale||'zh-CN',{minimumFractionDigits:mb<10?1:0,maximumFractionDigits:1})} MB`;}
const usage=computed(()=>{const value=status.value;if(!value)return '用量尚未完成统计';const detail=value.last_cleanup?`${size(value.used_bytes)} / ${value.settings.limit_mb.toLocaleString(languages?.snapshot.locale||'zh-CN')} MB · 原始页面 ${value.raw_count} · 解析结果 ${value.parsed_count}`:'用量尚未完成统计';return `${labels[value.state]||'状态未确认'} · ${detail}`;});
function report(e:unknown){if(e&&typeof e==='object'&&'message' in e){const value=e as {code?:string;message:string;path?:string};error.value=[value.code,value.message,value.path].filter(Boolean).join(' · ');}else error.value=String(e);}
watch(busy,value=>emit('busy',value));
watch(changed,value=>emit('dirty',Boolean(value)));
async function refresh(){
 if(busy.value)return;busy.value=true;error.value='';
 try{const result=await invoke<CacheStatus>('imdb_cache_status');if(!disposed){status.value=result;limit.value=result.settings.limit_mb;pending=null;conflict.value=false;}}
 catch(e){if(!disposed)report(e);}finally{busy.value=false;}
}
async function maintain(clear=false){
 if(busy.value||!status.value)return;
 if(!clear&&(!Number.isInteger(limit.value)||limit.value<64||limit.value>65536)){error.value='IMDb 抓取缓存上限必须是 64 到 65536 之间的整数 MB';return;}
 busy.value=true;error.value='';
 const settings={revision:status.value.settings.revision,limit_mb:clear?status.value.settings.limit_mb:limit.value};
 if(!pending||pending.clear!==clear||JSON.stringify(pending.settings)!==JSON.stringify(settings))pending={operation_id:crypto.randomUUID(),settings,clear};
 try{const result=await invoke<CacheStatus>('maintain_imdb_cache',{request:pending});if(!disposed){status.value=result;if(!clear)limit.value=result.settings.limit_mb;pending=null;}}
 catch(e){if(!disposed)report(e);}finally{busy.value=false;}
}
async function clearCache(){
 if(busy.value||confirming.value||disposed)return;confirming.value=true;emit('modal',true);
 try{if(await originalConfirm('确定清空 IMDb 抓取缓存？\n\n只会删除 IMDb 原始页面和解析结果，不会删除 NFO、AI 缓存、索引、浏览器会话、日志或任务记录。')&&!disposed)await maintain(true);}
 catch(e){if(!disposed)report(e);}finally{confirming.value=false;emit('modal',false);}
}
async function connect(){
 if(off||disposed)return;
 try{const unlisten=await listen<CacheStatus>('cache-changed',event=>{
  if(disposed||busy.value)return;
  const editing=changed.value;
  if(editing&&status.value?.settings.revision!==event.payload.settings.revision)conflict.value=true;
  status.value=event.payload;if(!editing)limit.value=event.payload.settings.limit_mb;
 });
 if(disposed){unlisten();return;}off=unlisten;listenerError.value='';
 }catch(e){if(!disposed)listenerError.value=`缓存状态实时同步失败：${String(e)}`;}
}
async function reconnect(){await connect();if(!disposed)await refresh();}
onMounted(reconnect);
onUnmounted(()=>{disposed=true;off?.();emit('modal',false);emit('busy',false);emit('dirty',false);});
</script>
<template>
 <div class="rootGroup cacheSettings">
  <div class="rootGroupHead"><h3>IMDb 缓存</h3><div class="rootActions cacheControls"><label for="imdbCacheLimit">上限</label><input id="imdbCacheLimit" v-model.number="limit" class="input" type="number" min="64" max="65536" step="1" inputmode="numeric" :disabled="busy"><span>MB</span><button class="btn" :disabled="busy||!status||conflict" @click="maintain()">保存缓存设置</button><button class="btn danger" :disabled="busy||confirming||!status" @click="clearCache">清空 IMDb 缓存</button></div></div>
  <div class="cacheUsage muted" :class="{bad:status&&['failed','over-limit'].includes(status.state)}" role="status">{{usage}}</div>
  <p v-if="conflict" class="failure" role="alert">缓存设置已在其他入口更改，请重新读取后再保存。</p><p v-if="changed" class="muted">缓存上限更改尚未保存。</p><p v-if="status?.protected_count" class="muted">{{status.protected_count}} 项缓存正在使用，完成当前获取后可再次整理。</p>
  <p v-if="listenerError" class="failure" role="alert">{{listenerError}}</p>
  <p v-if="error||status?.error" class="failure" role="alert">{{error||[status?.error?.code,status?.error?.message].filter(Boolean).join(' · ')}}</p><button v-if="error||status?.error||conflict||listenerError" class="btn" :disabled="busy" @click="reconnect">重新读取缓存状态</button>
 </div>
</template>
