"use client";
import { useState,useCallback,useMemo } from "react";
import { ReactFlow, Background, Controls, MiniMap, Handle, Position, useNodesState,useEdgesState,addEdge,MarkerType, type Node, type Edge, type NodeProps, type Connection } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { ArrowLeft, Zap, GitBranch, Braces, Timer, ListChecks, AlertTriangle, CheckCircle2, Plus, Save, Play, Trash2, Settings2 } from "lucide-react";
import type {Graph, GraphNode,GraphEdge,NodeType,Workflow} from "./types";
import {api,json} from "./types";

const nodeMeta={
 trigger:{icon:Zap,label:"Trigger",color:"#51d6c5"},
 transform:{icon:Braces,label:"Transform",color:"#9f9af8"},
 condition:{icon:GitBranch,label:"Condition",color:"#eab96b"},
 delay:{icon:Timer,label:"Delay",color:"#8db4ff"},
 log:{icon:ListChecks,label:"Log",color:"#93b7db"},
 fail:{icon:AlertTriangle,label:"Failure simulation",color:"#f48c9e"},
 finish:{icon:CheckCircle2,label:"Finish",color:"#5cce99"}
};
type Data={kind:NodeType;name:string;config:Record<string,unknown>};
type FlowNode=Node<Data,"flow">;
function FlowCard({data,selected}:NodeProps<FlowNode>){
 const m=nodeMeta[data.kind],Icon=m.icon;
 return <div className={"flow-card"+(selected?" selected":"")}>
  {data.kind!=="trigger"&&<Handle type="target" position={Position.Left} className="flow-handle"/>}
  <div className="flow-node-top"><span className="node-icon" style={{color:m.color,background:m.color+"20"}}><Icon size={19}/></span><span className="node-tag">{m.label}</span></div>
  <strong>{data.name}</strong>
  <small>{data.kind==="delay"?"Wait "+String(data.config.seconds??0)+" seconds":data.kind==="condition"?String(data.config.path??"field")+" "+String(data.config.operator??"eq"):data.kind==="transform"?Object.keys((data.config.fields??{}) as object).length+" fields":data.kind==="trigger"?"Event received":data.kind==="finish"?"Return output":data.kind==="fail"?"Retry simulation":"Record checkpoint"}</small>
  {data.kind==="condition"?<><Handle id="true" type="source" position={Position.Right} style={{top:"38%",background:"#5cce99"}}/><Handle id="false" type="source" position={Position.Right} style={{top:"75%",background:"#f48c9e"}}/></>:data.kind!=="finish"&&<Handle id="next" type="source" position={Position.Right} className="flow-handle"/>}
 </div>
}
const nodeTypes={flow:FlowCard};
const defaultConfig:Record<NodeType,Record<string,unknown>>={trigger:{},transform:{fields:{processed:true}},condition:{path:"total",operator:"gte",value:100},delay:{seconds:10},log:{message:"Checkpoint reached"},fail:{until_attempt:2},finish:{}};
const edgeStyle=(branch:string)=>({stroke:branch==="true"?"#5cce99":branch==="false"?"#f48c9e":"#708599",strokeWidth:2});
function convertNodes(g:Graph):FlowNode[]{return g.nodes.map(n=>({id:n.id,type:"flow",position:{x:n.x,y:n.y},data:{kind:n.type,name:n.name,config:n.config}}))}
function convertEdges(g:Graph):Edge[]{return g.edges.map((e,i)=>({id:"edge-"+i,source:e.source,target:e.target,sourceHandle:e.branch,animated:false,label:e.branch==="next"?undefined:e.branch,style:edgeStyle(e.branch),markerEnd:{type:MarkerType.ArrowClosed,color:edgeStyle(e.branch).stroke}}))}
export default function Editor({workflow,onBack,onSaved,onRun,canEdit}:{workflow:Workflow;onBack:()=>void;onSaved:(w:Workflow)=>void;onRun:()=>void;canEdit:boolean}){
 const [nodes,setNodes,onNodesChange]=useNodesState(convertNodes(workflow.graph));
 const [edges,setEdges,onEdgesChange]=useEdgesState(convertEdges(workflow.graph));
 const [name,setName]=useState(workflow.name),[description,setDescription]=useState(workflow.description);
 const [active,setActive]=useState(workflow.active),[schedule,setSchedule]=useState(String(workflow.schedule_seconds??""));
 const [revision,setRevision]=useState(workflow.revision);
 const [selected,setSelected]=useState<string|null>(null),[configText,setConfigText]=useState("");
 const [error,setError]=useState(""),[saving,setSaving]=useState(false),[dirty,setDirty]=useState(false);
 const current=nodes.find(n=>n.id===selected);
 const onConnect=useCallback((c:Connection)=>{
   if(!canEdit)return;setDirty(true);
   const branch=c.sourceHandle||"next";setEdges(old=>addEdge({...c,label:branch==="next"?undefined:branch,style:edgeStyle(branch),markerEnd:{type:MarkerType.ArrowClosed,color:edgeStyle(branch).stroke}},old.filter(e=>!(e.source===c.source&&e.sourceHandle===c.sourceHandle))));
 },[setEdges,canEdit]);
 function commitDraft(){
   if(!current||!canEdit||configText===JSON.stringify(current.data.config,null,2))return true;
   return updateConfig();
 }
 function choose(n:FlowNode){
   if(n.id===selected)return;
   if(!commitDraft())return;
   setSelected(n.id);setConfigText(JSON.stringify(n.data.config,null,2));setError("");
 }
 function add(kind:NodeType){
   if(!commitDraft())return;
   const id=crypto.randomUUID().replace(/-/g,"").slice(0,16);
   const node:FlowNode={id,type:"flow",position:{x:160+nodes.length*45,y:260+nodes.length*15},data:{kind,name:nodeMeta[kind].label,config:defaultConfig[kind]}};
   setNodes(v=>[...v,node]);setSelected(node.id);setConfigText(JSON.stringify(node.data.config,null,2));setDirty(true);
 }
 function updateConfig(){
   if(!current)return false;
   try{const v=JSON.parse(configText);if(!v||typeof v!=="object"||Array.isArray(v))throw Error("Configuration must be a JSON object");setNodes(old=>old.map(n=>n.id===selected?{...n,data:{...n.data,config:v}}:n));setDirty(true);setError("");return true;}catch(e){setError((e as Error).message);return false}
 }
 async function save(){
   setSaving(true);setError("");
   try{
     const graph:Graph={nodes:nodes.map(n=>({id:n.id,type:n.data.kind,name:n.data.name,x:n.position.x,y:n.position.y,config:n.data.config})),edges:edges.map(e=>({source:e.source,target:e.target,branch:(e.sourceHandle||"next") as GraphEdge["branch"]}))};
     if(current){const v=JSON.parse(configText);if(!v||Array.isArray(v)||typeof v!=="object")throw Error("Configuration must be an object");graph.nodes=graph.nodes.map(n=>n.id===selected?{...n,config:v}:n);}
     const w=await api<Workflow>("/workflows/"+workflow.id,json("PUT",{name,description,graph,active,schedule_seconds:schedule?Number(schedule):null,revision}));
     setRevision(w.revision);setNodes(convertNodes(w.graph));setDirty(false);onSaved(w);
   }catch(e){setError((e as Error).message)}finally{setSaving(false)}
 }
 return <div className="editor-shell">
   <div className="editor-bar"><button className="icon-btn" onClick={()=>{if(!dirty||confirm("Discard unsaved workflow changes?"))onBack()}} aria-label="Back"><ArrowLeft size={20}/></button><div className="editor-title"><input aria-label="Workflow name" value={name} disabled={!canEdit} onChange={e=>{setName(e.target.value);setDirty(true)}}/><span>Revision {revision} {dirty?"· Unsaved changes":""}</span></div><div className="editor-actions"><button className="button secondary" disabled={dirty||!active} onClick={onRun}><Play size={16}/> Run</button>{canEdit&&<button className="button primary" onClick={save} disabled={saving}><Save size={16}/>{saving?"Saving…":"Save workflow"}</button>}</div></div>
   {error&&<div className="alert error">{error}</div>}
   <div className="editor-body">
    {canEdit&&<aside className="node-palette"><h3>Nodes</h3><p>Add a step, then connect its handles on the canvas.</p>{(Object.keys(nodeMeta) as NodeType[]).filter(t=>t!=="trigger").map(t=>{const Icon=nodeMeta[t].icon;return <button key={t} onClick={()=>add(t)} className="palette-item"><Icon size={18} style={{color:nodeMeta[t].color}}/><span>{nodeMeta[t].label}</span><Plus size={14}/></button>})}<small>Drag nodes to arrange them. Select an edge and press Delete to remove it.</small></aside>}
    <section className="flow-canvas"><ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={c=>{onNodesChange(c);if(c.some(x=>x.type==="position"||x.type==="remove"))setDirty(true)}} onEdgesChange={c=>{onEdgesChange(c);if(c.some(x=>x.type==="remove"))setDirty(true)}} onConnect={onConnect} onNodeClick={(_,n)=>choose(n)} onPaneClick={()=>{if(commitDraft()){setSelected(null);setConfigText("")}}} nodesDraggable={canEdit} nodesConnectable={canEdit} deleteKeyCode={canEdit?["Delete","Backspace"]:null} fitView fitViewOptions={{padding:.24}} minZoom={.25} maxZoom={1.6} colorMode="dark" proOptions={{hideAttribution:false}}><Background gap={20} size={1} color="#263344"/><Controls/><MiniMap zoomable pannable nodeColor={n=>nodeMeta[(n.data as Data).kind].color}/></ReactFlow></section>
    <aside className="inspector">
      {current?<><div className="inspector-title"><Settings2 size={17}/><h3>Node settings</h3></div><label>Display name<input value={current.data.name} disabled={!canEdit} onChange={e=>{setNodes(old=>old.map(n=>n.id===selected?{...n,data:{...n.data,name:e.target.value}}:n));setDirty(true)}}/></label><label>Configuration (JSON)<textarea spellCheck={false} rows={12} value={configText} disabled={!canEdit} onChange={e=>{setConfigText(e.target.value);setDirty(true)}}/></label>
       <p className="hint">{current.data.kind==="transform"?'Set fields to constants, or {"$path":"customer"} to copy an input field.':current.data.kind==="condition"?"Choose path, operator (eq, ne, exists, gt, gte, lt, lte, contains), and value. Connect both branches.":current.data.kind==="delay"?"seconds: 1–3600. This releases the worker until the next step.":current.data.kind==="fail"?"until_attempt: 1–5. Simulates transient failures for reliability testing.":"Use the JSON configuration above."}</p>{canEdit&&<><button className="button secondary full" onClick={updateConfig}>Apply configuration</button>{current.data.kind!=="trigger"&&<button className="button danger full" onClick={()=>{setNodes(v=>v.filter(n=>n.id!==selected));setEdges(v=>v.filter(e=>e.source!==selected&&e.target!==selected));setSelected(null);setDirty(true)}}><Trash2 size={15}/> Remove node</button>}</>}</>:
      <><h3>Workflow settings</h3><label>Description<textarea rows={4} disabled={!canEdit} value={description} onChange={e=>{setDescription(e.target.value);setDirty(true)}}/></label><label className="check-row"><input type="checkbox" disabled={!canEdit} checked={active} onChange={e=>{setActive(e.target.checked);setDirty(true)}}/> Active workflow</label><label>Schedule interval (seconds)<input type="number" min={60} max={86400} placeholder="Manual only" disabled={!canEdit} value={schedule} onChange={e=>{setSchedule(e.target.value);setDirty(true)}}/></label><p className="hint">Leave blank to disable scheduled runs. Minimum interval is 60 seconds. Each run keeps a snapshot of this revision.</p></>}
    </aside>
   </div>
 </div>
}
