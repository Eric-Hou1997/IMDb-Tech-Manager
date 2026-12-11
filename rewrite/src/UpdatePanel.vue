<script setup lang="ts">
import {version as appVersion} from '../package.json';
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import { invoke } from '@tauri-apps/api/core';
import { listen, type UnlistenFn } from '@tauri-apps/api/event';
import type { InstallationIdentity, UpdateProgress } from './contracts';
const identity=ref<InstallationIdentity|null>(null),progress=ref<UpdateProgress|null>(null),busy=ref(false),error=ref(''),installPrompt=ref(false),checking=ref(false),installFailed=ref(false);
const props=defineProps<{active:boolean}>();
let unlisten:UnlistenFn|undefined;let alive=true,ready=false;
const failure=(value:unknown)=>{const e=value as {code?:string;message?:string};return e?.code==='update-package-manager'?'请从 GitHub Release 下载对应 DEB/RPM 包，并使用系统包管理器升级。':e?.message||String(value);};
const installText=computed(()=>identity.value?.os==='windows'?'将下载并验证新版；软件会退出，运行对应架构的安装程序，然后尝试重新启动。':identity.value?.channel==='appimage'?'将下载并验证新版；软件会退出、替换当前 AppImage，然后尝试重新启动。':'将下载并验证新版；软件会退出、自动替换当前');
async function check(){if(busy.value||!alive)return;busy.value=true;checking.value=true;error.value='';installPrompt.value=false;installFailed.value=false;try{const value=await invoke<UpdateProgress>('update_check',{id:crypto.randomUUID()});if(alive)progress.value=value;}catch(e){if(alive)error.value=failure(e);}finally{if(alive){busy.value=false;checking.value=false;}}}
async function install(){if(!progress.value||busy.value||!alive)return;busy.value=true;error.value='';try{const value=await invoke<UpdateProgress>('update_install',{id:progress.value.operation_id});if(alive)progress.value=value;}catch(e){if(alive){error.value=failure(e);installFailed.value=true;}}finally{if(alive)busy.value=false;}}
function activate(){if(progress.value?.phase==='available'&&!error.value)installPrompt.value=true;else void check();}
watch(()=>props.active,value=>{if(value&&ready&&alive)void check();});
onMounted(async()=>{try{identity.value=await invoke<InstallationIdentity>('update_identity');progress.value=await invoke<UpdateProgress|null>('update_status');const stop=await listen<UpdateProgress>('update-progress',event=>{if(alive)progress.value=event.payload;});if(!alive){stop();return;}unlisten=stop;ready=true;if(props.active)await check();}catch(e){if(alive)error.value=failure(e);}});
onUnmounted(()=>{alive=false;unlisten?.();});
const labels:Record<string,string>={'checking':'检查更新','available':'可更新','up-to-date':'已是最新版本','downloading':'正在下载','verifying':'正在验签','installing':'正在安装','installed-awaiting-health':'等待新版启动验证','verified':'更新已验证','failed':'更新失败','cancelled':'已取消','interrupted':'上次更新已中断','recovery-required':'需要恢复检查'};
const stateText=computed(()=>checking.value?'正在检查 GitHub 正式发布…':error.value&&!installFailed.value?`检查失败：${error.value}`:progress.value?.phase==='available'?`最新版本 ${progress.value.version} 可用`:progress.value?.phase==='up-to-date'?`已是最新版本 ${progress.value.version||appVersion}`:progress.value?labels[progress.value.phase]||progress.value.phase:'尚未检查更新');
const checkText=computed(()=>checking.value?'正在检查…':error.value&&!installFailed.value?'重试检查':progress.value?.phase==='available'?'下载并安装':progress.value?.phase==='up-to-date'?'已是最新版本':'检查更新');
</script>
<template>
 <div class="aboutUpdate"><div><strong>软件更新</strong><span id="techUpdateState" class="aboutUpdateState" role="status">{{stateText}}<template v-if="progress?.phase==='downloading'"> · {{progress.downloaded}} / {{progress.total||'?'}} B</template></span></div><button id="checkTechUpdate" class="btn ghostYellow" :disabled="busy" @click="activate">{{checkText}}</button></div>
 <div v-if="installPrompt" id="techInstallPrompt" class="aboutInstall"><strong>最新版本可用</strong><p>{{installText}}<template v-if="identity?.os!=='windows'&&identity?.channel!=='appimage'"> <code>IMDb Tech Manager.app</code>，然后尝试重新启动。</template></p><p v-if="identity?.os==='darwin'" class="muted">若 macOS 阻止新版启动，请在“隐私与安全性”中手动选择“仍要打开”。</p><div><button id="cancelTechInstall" class="btn" :disabled="busy" @click="installPrompt=false">取消</button><button id="confirmTechInstall" class="btn yellow" :disabled="busy" @click="install">{{busy?'正在下载并验证…':installFailed?'重试下载并安装':'继续下载并安装'}}</button></div></div>
 <p v-if="installFailed||progress?.error" class="failure" role="alert">{{error||failure(progress?.error)}}</p>
</template>
