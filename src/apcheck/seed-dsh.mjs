import {zstdCompressSync} from 'node:zlib'
import fs from 'node:fs'
import path from 'node:path'
import {pathToFileURL} from 'node:url'
import {randomUUID} from 'node:crypto'
const mod=async n=>import(pathToFileURL(path.resolve(process.argv[2], 'dsh-'+n,'lib/index.js')))
const {sessionFormatCatalog:c}=await mod('session-format-catalog')
const {validateSessionLog}=await mod('session-store')
const {SESSION_FORMAT_VERSION:version}=await mod('session')
const base=path.resolve(process.argv[3])
const long=Number(process.argv[4])
if(!Number.isInteger(long)||long<32||long>512)throw Error('invalid fixture size')
fs.mkdirSync(base)
const cwd=path.join(base,'web-project')
fs.mkdirSync(cwd)
const folder=path.join(base,'web-framed','sessions','--'+cwd.replace(/[\\/:]+/g,'-')+'--')
// Keep both sessions and every synthetic event in the past at the maximum size.
const origin=Date.now()-(long+1)*1000-8*long
for(const count of [3,long]){
 const id='apcheck-isolated-'+count
 const header={id,version,createdAt:origin+count*1000,cwd,isSeeded:false,delegationDepth:0}
 const events=[]
 const add=(type,data,append=false)=>events.push({type,data,seq:events.length,time:header.createdAt+events.length,...(append?{surfaceOp:'append'}:{})})
 for(let turn=1;turn<=count;turn++){
   const point={turn,step:1}
   add('turn/start',{turn})
   add('step/start',point)
   if(turn===1)add('system/message',{...point,message:{id:randomUUID(),role:'system',content:[],source:{kind:'system-prompt'}}},true)
   add('user/message',{id:randomUUID(),role:'user',source:{kind:'user'},content:[{type:'text',text:'Local fixture '+count+' question '+turn}]},true)
   add('assistant/message',{...point,message:{id:randomUUID(),role:'assistant',content:[{type:'text',text:'Local answer '+count+' marker '+turn}],source:{kind:'model',provider:'deepseek-chat-export',model:'deepseek-chat-export'}},stream:[]},true)
   add('step/end',point)
   add('turn/end',{turn,reason:{kind:'completed'}})
   if(turn===1)add('session/title',{title:'APCheck sample '+count,messageSeqs:[],source:{kind:'user'}})
 }
 if(events.at(-1).time>Date.now())throw Error('fixture clock drift')
 validateSessionLog(header,events)
 // The list API reads the first Zstandard frame as a standalone header.
 const data=[c.encodeCurrentHeader(header,0),...events.map(e=>c.encodeCurrentEvent(e))].map(x=>JSON.stringify(x)).join('\n')+'\n'
 fs.mkdirSync(path.join(folder,id),{recursive:true})
 fs.writeFileSync(path.join(folder,id,'session.v'+version+'.jsonl.zstd'),Buffer.concat(data.trimEnd().split('\n').map(line=>zstdCompressSync(Buffer.from(line+'\n')))),{flag:'wx'})
 console.log('validated',version,count,events.length)
}
const id=randomUUID()
const stamp=new Date().toISOString()
const workspace={
  unit:{name:'workspace',version:2},
  global:{initialized:true,workspaceIds:[id],archivedSessionIds:[],pinnedSessionIds:[],defaultWorkspaceId:id},
  tables:{workspaces:{[id]:{
    path:cwd,title:'Local drill',sessionIds:['apcheck-isolated-'+long,'apcheck-isolated-3'],
    createdAt:stamp,updatedAt:stamp
  }}}
}
const dest=path.join(base,'web-framed','storages')
fs.mkdirSync(dest,{recursive:true})
fs.writeFileSync(path.join(dest,'workspace.json'),JSON.stringify(workspace),{flag:'wx'})
