// Pure calculations. Progress is independent of time spent; no weighted project completion is inferred.
export type Department = { code: string; label: string }
export type Project = { id: number; code: string; name: string; kind: string }
export type Metrics = { seconds: number; person_days: number; expected_updates: number; submitted_updates: number; employee_ids: number[] }
export type Automatic = {mode:"quantity"|"tasks";progress:number|null;items:number;completed_tasks?:number;note:string;groups:{unit:string;total:string;production:string;qc:string;qa:string;progress:number}[];employees:{employee_id:number;name:string;stage:string;unit:string;total:string;done:string;assigned:number;finished:number;progress:number|null}[]}
export type DashboardRow = {
  id:number; department_code:string; start_date:string; due_date:string; status:string;
  progress:number|string|null; project:Project; overdue:boolean;
  metrics:Pick<Metrics,'seconds'|'person_days'>; automatic?:Automatic;
  summary_only?:boolean; staff_count?:number;
  breakdown?:Pick<Automatic,'mode'|'items'|'groups'|'completed_tasks'>
}
export type Contribution = DashboardRow & {
  scope:string; priority:string; stored_status?:string; version:number;
  final_summary:string|null; metrics:Metrics
}
export type DistributionMode = 'projects' | 'hours' | 'allocation'
export type ChartSlice = { key: string; label: string; value: number; color: string }
export const palette = ['#2563eb','#0d9488','#d97706','#7c3aed','#db2777','#0891b2','#65a30d','#475569','#9333ea','#b45309','#0284c7','#be123c']
const fixedColors: Record<string,string> = {software_team:'#7c3aed',lidar:'#2563eb',ortho:'#0d9488',drone:'#d97706',civil:'#db2777',mobile_mapping:'#0891b2',laser_scanning:'#65a30d',bd:'#475569',survey:'#9333ea'}
export function departmentColor(code: string) { return fixedColors[code] || palette[Array.from(code).reduce((s,c)=>s+c.charCodeAt(0),0)%palette.length] }
export function departmentLabel(code:string, catalog:Department[]) { return catalog.find(d=>d.code===code)?.label || code.replace(/_/g,' ').replace(/\b\w/g,c=>c.toUpperCase()) }
export const active = (r:DashboardRow) => r.status==='active'||r.status==='on_hold'
export function progressValue(r:DashboardRow) { if(r.progress===null)return null; const n=Number(r.progress); return Number.isFinite(n)?Math.min(100,Math.max(0,n)):null }
export function averageProgress(rows:DashboardRow[]) { const eligible=rows.filter(r=>r.status!=='cancelled').map(progressValue).filter((v):v is number=>v!==null);return eligible.length?eligible.reduce((s,v)=>s+v,0)/eligible.length:null }
export function departmentGroups(rows:DashboardRow[],catalog:Department[], selected:string) {
  const depts=new Map(catalog.map(d=>[d.code,d])); for(const r of rows) if(!depts.has(r.department_code)) depts.set(r.department_code,{code:r.department_code,label:departmentLabel(r.department_code,catalog)})
  return [...depts.values()].filter(d=>!selected||d.code===selected).sort((a,b)=>a.label.localeCompare(b.label)).map(d=>({...d,rows:rows.filter(r=>r.department_code===d.code)}))
}
export function statusSlices(rows:DashboardRow[]):ChartSlice[] {
  return [{key:'active',label:'In progress',color:'#2563eb'},{key:'on_hold',label:'On hold',color:'#d97706'},{key:'completed',label:'Completed',color:'#16a34a'},{key:'cancelled',label:'Cancelled',color:'#94a3b8'}].map(s=>({...s,value:rows.filter(r=>r.status===s.key).length}))
}
export function distribution(rows:DashboardRow[],catalog:Department[],mode:DistributionMode,by:'department'|'project'):ChartSlice[] {
  const groups=new Map<string,ChartSlice>()
  for (const r of rows) {
    if(mode==='projects'&&r.status==='cancelled') continue
    const key=by==='department'?r.department_code:String(r.project.id)
    const value=mode==='projects'?1:mode==='hours'?r.metrics.seconds/3600:r.metrics.person_days
    const old=groups.get(key)
    groups.set(key,{key,label:by==='department'?departmentLabel(key,catalog):`${r.project.name} (${r.project.code})`,value:(old?.value||0)+(Number.isFinite(value)?Math.max(0,value):0),color:by==='department'?departmentColor(key):palette[Number(key)%palette.length]})
  }
  return [...groups.values()].sort((a,b)=>b.value-a.value||a.label.localeCompare(b.label))
}
export function daysUntil(due:string,today:string) {if(!due)return Number.POSITIVE_INFINITY;return Math.round((Date.parse(due+'T00:00:00Z')-Date.parse(today+'T00:00:00Z'))/86400000)}
export function deadlineRows(rows:DashboardRow[]) {return rows.filter(r=>active(r)&&Boolean(r.due_date)).sort((a,b)=>a.due_date.localeCompare(b.due_date)||a.id-b.id)}
export function formatDate(date:string) {return !date?'Not set':/^\d{4}-\d{2}-\d{2}$/.test(date)?date.split('-').reverse().join('/'):date}
export const statusLabel = (s:string) => ({active:'In progress',on_hold:'On hold',completed:'Completed',cancelled:'Cancelled'} as Record<string,string>)[s] || s
