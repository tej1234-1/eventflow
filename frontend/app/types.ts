export type User = {id:string; name:string; email:string; role:"owner"|"member"; workspace:{id:string;name:string;slug:string}};
export type NodeType = "trigger"|"transform"|"condition"|"delay"|"log"|"fail"|"finish";
export type GraphNode = {id:string;type:NodeType;name:string;x:number;y:number;config:Record<string,unknown>};
export type GraphEdge = {source:string;target:string;branch:"next"|"true"|"false"};
export type Graph = {nodes:GraphNode[];edges:GraphEdge[]};
export type Workflow = {id:string;name:string;description:string;graph:Graph;revision:number;active:boolean;webhook_enabled:boolean;schedule_seconds:number|null;next_schedule_at:string|null;created_at:string;updated_at:string};
export type Run = {id:string;workflow_id:string;workflow_name:string;revision:number;trigger:string;state:string;current_node:string|null;attempt:number;total_attempts:number;available_at:string;created_at:string;started_at:string|null;finished_at:string|null;error:string|null;payload?:Record<string,unknown>;result?:Record<string,unknown>|null;context?:Record<string,unknown>};
export type Step = {id:string;sequence:number;node_id:string;node_name:string;state:string;attempt:number;message:string;output:Record<string,unknown>|null;created_at:string};
export type Stats = {workflows:number;active_workflows:number;states:Record<string,number>;today_runs:number;daily_limit:number;run_retention_days:number;max_event_bytes:number;activity:{day:string;succeeded:number;failed:number;total:number}[]};
export type Audit = {id:string;actor:string;action:string;resource:string;created_at:string};
export const API_ROOT=(process.env.NEXT_PUBLIC_API_URL||"").replace(/\/$/,"");
export class ApiError extends Error { constructor(public status:number,message:string){super(message);} }
export async function api<T>(path:string, options:RequestInit={}):Promise<T>{
 const r=await fetch(API_ROOT+"/api"+path,{...options,credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json",...options.headers}});
 if(!r.ok){
   let msg="Request failed ("+r.status+")";
   try{const d=await r.json();msg=typeof d.detail==="string"?d.detail:Array.isArray(d.detail)?d.detail.map((x:{msg:string})=>x.msg).join("; "):msg;}catch{}
   throw new ApiError(r.status,msg);
 }
 return r.json();
}
export function json(method:string,data?:unknown):RequestInit{return {method,body:data===undefined?undefined:JSON.stringify(data)}}
export function time(value?:string|null){return value ? new Date(value).toLocaleString(undefined,{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}) : "—";}
