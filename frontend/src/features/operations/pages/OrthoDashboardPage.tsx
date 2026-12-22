import { ProjectProjectionPanel } from '../components/ProjectProjectionPanel'
import { CheckCircle2, ClipboardList, Eye, EyeOff, RefreshCcw, Send, ShieldCheck, Truck, UserRoundCog, Users, Workflow } from 'lucide-react'
import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { DashboardHeader } from '../../../components/DashboardHeader'
import { StatCard } from '../../../components/StatCard'
import { useAuth } from '../../../context/AuthContext'
import { useDashboardGreeting } from '../../../hooks/useDashboardGreeting'
import { apiFetch } from '../../../lib/api'
import { PMBillingBasisPanel } from '../../commercial/components/PMBillingBasisPanel'
import { ItemStageActivityControls, type ActivityItem } from '../components/ItemStageActivityControls'
import { AssignmentReviewControls } from '../components/AssignmentReviewControls'
import { CLDGroupReviewControls } from '../components/CLDGroupReviewControls'
import { CLDGroupDeliveryControls } from '../components/CLDGroupDeliveryControls'
import { ImportedAllocationPanel, MasterImportPanel } from '../components/WorkAllocationPanel'
import '../operations.css'

type Employee = { id:number; full_name:string; email:string; employee_id?:string|null; department?:string|null; designation?:string|null }
type Member = Employee & { user_id:number; member_role:'team_leader'|'production'|'qc'|'qa' }
type Assignment = { id:number; full_name:string; email:string; employee_id?:string|null } | null
type DailyUpdate = {id:number;update_date:string;work_type?:string|null;quantity_completed:number;progress_percent?:number|null;files_completed:number;hours_spent?:number|null;status:string;blockers?:string|null;remarks?:string|null;created_at:string}
type AssigneeLite = {id:number;full_name?:string|null}
type Package = {
  id:number; package_code:string; area_name:string; quantity?:number|null; quantity_unit:string; target_date?:string|null; instructions?:string|null; lot_batch?:string|null;
  current_stage:string; production_state:string; qc_state:string; qa_state:string; rework_source?:string|null; rework_cycle_id?:number|null; rework_cycle_number?:number|null; rework_of_package_code?:string|null; rework_of_package_id?:number|null; client_feedback_rework?:boolean; approved_change_request_execution?:boolean;
  cumulative_completed:number; remaining_quantity:number; progress_percent:number; files_completed:number; my_roles:string[];
  can_daily_activity:boolean; can_complete_production:boolean; can_qc:boolean; can_qa:boolean; can_deliver:boolean;
  daily_updates:DailyUpdate[]; review_history:{review_type:string;attempt_no:number;decision:string;comments?:string|null;created_at:string}[];
  assignments?:{team_leader:Assignment;production:Assignment;qc:Assignment;qa:Assignment};
  has_items?:boolean; files_expected?:number; files_production_done?:number; files_qc_passed?:number; files_qa_passed?:number; files_delivered?:number; stage_bucket?:string|null; ready_for_delivery?:boolean;
  display_stage?:string|null; ready_eligible?:boolean; delivered?:boolean; delivered_at?:string|null;
  items?:ActivityItem[];

  item_assignees?:{production?:AssigneeLite[];qc?:AssigneeLite[];qa?:AssigneeLite[];team_leader?:AssigneeLite[]}
}
type ReworkSource = {id:number;bd_bulk_ineligible_reason?:string|null;package_code:string;area_name:string;quantity?:number|null;quantity_unit?:string|null;current_stage:string;team_leader_name?:string|null;production_user_id?:number|null;production_name?:string|null;qc_user_id?:number|null;qc_name?:string|null;qa_user_id?:number|null;qa_name?:string|null;carry_forward:{production:boolean;qc:boolean;qa:boolean}}
type Rework = {bulk_file_allocation?:boolean;client_feedback_rework?:boolean;operation_completed?:boolean;can_complete_operation?:boolean;cycle_id:number;cycle_number:number;cycle_type:string;cycle_label:string;status:string;team_mode?:string|null;reason:string;client_feedback?:string|null;change_request_code?:string|null;project_manager_name?:string|null;team_leader_id?:number|null;team_leader_name?:string|null;can_confirm_team:boolean;can_allocate:boolean;original_packages:ReworkSource[]}
type Project = {
  project_id:number; project_code:string; client_code?:string|null; start_date?:string|null; end_date?:string|null; workflow_status:string;
  my_roles:string[]; summary:{packages:number;production:number;qc:number;qa:number;delivery_ready:number;delivered:number;production_progress_percent?:number;workflow_progress_percent?:number}; packages:Package[];
  bd_review_cycle_id?:number; rework?:Rework|null; can_manage_team:boolean; can_allocate_work:boolean; can_complete_project:boolean; scope_text?:string|null;quantity?:number|null;quantity_unit?:string|null;priority?:string|null;members?:Member[]
}
type OrthoDashboard = {viewer_mode:'project_manager'|'participant'|'read_only';projects:Project[];employees:Employee[]}
type TeamDraft={team_leader_user_id:string;production_user_ids:number[];qc_user_ids:number[];qa_user_ids:number[]}
type ProjectionDraft = {
  enabled: boolean
  estimation_mode: 'total' | 'role_wise'
  estimated_total_hours: string
  production_hours: string
  qc_hours: string
  qa_hours: string
  daily_working_hours: string
  revision_reason: string
}

const emptyProjection: ProjectionDraft = {
  enabled: false,
  estimation_mode: 'total',
  estimated_total_hours: '',
  production_hours: '',
  qc_hours: '',
  qa_hours: '',
  daily_working_hours: '8',
  revision_reason: ''
}

type ReworkAllocationDraft={package_code:string;area_name:string;quantity:string;quantity_unit:string;target_date:string;instructions:string;production_user_id:string;qc_user_id:string;qa_user_id:string;rework_of_package_id:string;correct:boolean;correction_reason:string}
type AllocationDraft={package_code:string;area_name:string;quantity:string;quantity_unit:string;target_date:string;instructions:string;production_user_id:string;qc_user_id:string;qa_user_id:string}
type DailyDraft={work_type:string;quantity_completed:string;files_completed:string;hours_spent:string;status:string;blockers:string;remarks:string}
// One shared operational dashboard for every performing department; only the label changes per PM role.
const DEPARTMENT_ROLE_LABELS:Record<string,string>={ortho:'Ortho',lidar:'LiDAR',survey:'Survey',mobile_mapping:'Mobile Mapping',laser_scanning:'Laser Scanning',civil:'Civil'}
const DEPARTMENT_CODE_LABELS:Record<string,string>={ortho:'Ortho',lidar:'LiDAR',survey:'Survey',mobile_mapping:'Mobile Mapping',laser_scanning:'Laser Scanning',civil:'Civil'}
const emptyAllocation:AllocationDraft={package_code:'',area_name:'',quantity:'',quantity_unit:'km',target_date:'',instructions:'',production_user_id:'',qc_user_id:'',qa_user_id:''}
const emptyDaily:DailyDraft={work_type:'Production',quantity_completed:'',files_completed:'0',hours_spent:'',status:'on_track',blockers:'',remarks:''}
const emptyReworkAllocation:ReworkAllocationDraft={...emptyAllocation,rework_of_package_id:'',correct:false,correction_reason:''}

function label(value:string){return value.replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase())}
function localDate(){return new Date().toISOString().slice(0,10)}
function uniqMembers(rows:Member[]|undefined,role:string){const seen=new Set<number>();return (rows??[]).filter(r=>r.member_role===role&&!seen.has(r.user_id)&&seen.add(r.user_id))}

function bdFeedbackReviewItems(project:Project|null, viewerId:number|undefined):ActivityItem[]{
  const cycleId=project?.bd_review_cycle_id
  if(cycleId==null||viewerId==null)return []
  const items=new Map<number,ActivityItem>()
  for(const pkg of project?.packages??[]){
    if((pkg.client_feedback_rework!==true&&pkg.approved_change_request_execution!==true)||pkg.rework_cycle_id!==cycleId)continue
    for(const item of pkg.items??[]){
      if(item.is_active===false||(item.qc_user_id!==viewerId&&item.qa_user_id!==viewerId))continue
      items.set(item.work_package_item_id,item)
    }
  }
  return [...items.values()]
}

// Approved additional scope only: reuse the existing two-step cycle delivery controls.
function approvedChangeDeliveryGroup(project:Project|null, viewerId:number|undefined){
  const rw=project?.rework
  if(!project||!rw||viewerId==null||rw.cycle_type!=='APPROVED_CHANGE_REQUEST'||
    !['REWORK_PRODUCTION','REWORK_QC','REWORK_QA'].includes(rw.status))return null
  const isTL=project.my_roles.includes('team_leader')&&!project.my_roles.includes('project_manager')&&rw.team_leader_id===viewerId
  if(!isTL)return null
  const packages=project.packages.filter(p=>p.approved_change_request_execution===true&&p.rework_cycle_id===rw.cycle_id&&p.has_items)
  const activeItems=packages.flatMap(p=>(p.items??[]).filter(i=>i.is_active!==false))
  if(!activeItems.length)return null
  // Readiness is package-wide. Do not submit one QA-passed file from an
  // otherwise incomplete package; the existing server endpoint checks all files.
  const items=packages.filter(p=>p.ready_eligible===true&&!p.delivered&&p.current_stage!=='delivered'&&
    (!p.ready_for_delivery||p.can_deliver)).flatMap(p=>(p.items??[]).filter(i=>i.is_active!==false))
  return {cycleId:rw.cycle_id,cycleNumber:rw.cycle_number,total:activeItems.length,items}
}

export function OrthoDashboardPage(){
  const [searchParams] = useSearchParams()
  const requestedProjectId = Number(searchParams.get('project') || 0) || null
  const { user }=useAuth()
  const greeting=useDashboardGreeting()
  const [data,setData]=useState<OrthoDashboard|null>(null); const [selectedId,setSelectedId]=useState<number|null>(null)
  const [error,setError]=useState(''); const [notice,setNotice]=useState(''); const [busy,setBusy]=useState(false)
  const [teamDrafts,setTeamDrafts]=useState<Record<number,TeamDraft>>({}); const [allocation,setAllocation]=useState<AllocationDraft>(emptyAllocation)
  const [reworkMode,setReworkMode]=useState<Record<number,'reuse'|'adjust'>>({}); const [reworkRemarks,setReworkRemarks]=useState<Record<number,string>>({}); const [reworkAllocation,setReworkAllocation]=useState<ReworkAllocationDraft>(emptyReworkAllocation)
  const [daily,setDaily]=useState<Record<number,DailyDraft>>({})
  const [projectionDrafts,setProjectionDrafts]=useState<Record<number,ProjectionDraft>>({})
  const [expandedDeliveredPackages,setExpandedDeliveredPackages]=useState<Record<number,boolean>>({})

  const loadVersion = useRef(0)
  function load(){
    const version = ++loadVersion.current
    setError('')
    return apiFetch<OrthoDashboard>('/operations/workflow/ortho/dashboard').then(async initial=>{
      if(version !== loadVersion.current)return
      let v=initial
      let initialized=false
      let initializationError=''
      // Client correction and approved additional scope only, with no legacy
      // activity conversion. Never runs for a non-Team-Lead viewer.
      const pending=initial.projects.flatMap(project=>
        project.rework?.status==='REWORK_PRODUCTION' && project.rework.team_leader_id===user?.id
          ? project.packages.filter(pkg=>!pkg.has_items && pkg.current_stage==='not_started' && (pkg.client_feedback_rework===true || (pkg.approved_change_request_execution===true && !pkg.daily_updates.length && !pkg.review_history.length))).map(pkg=>pkg.id)
          : []
      )
      for(const packageId of pending){
        try{
          const result=await apiFetch<{created:number}>(`/operations/workflow/ortho/work-packages/${packageId}/initialize-bd-feedback-files`,{method:'POST'})
          if(result.created>0)initialized=true
        }catch(e){
          if(!initializationError)initializationError=e instanceof Error?e.message:'Unable to initialize original rework files'
        }
      }
      if(initialized)v=await apiFetch<OrthoDashboard>('/operations/workflow/ortho/dashboard')
      if(version !== loadVersion.current)return
      setData(v)
      setSelectedId(current=>current&&v.projects.some(p=>p.project_id===current)?current:((requestedProjectId&&v.projects.some(p=>p.project_id===requestedProjectId)?requestedProjectId:null)??v.projects[0]?.project_id??null))
      if(initializationError)setError(`BD rework automatic file setup: ${initializationError}`)
    }).catch(e=>{if(version === loadVersion.current)setError(e instanceof Error?e.message:'Unable to load Ortho workflow')})
  }
  useEffect(()=>{ void load(); return ()=>{ loadVersion.current++ } },[])
  const selected=useMemo(()=>data?.projects.find(p=>p.project_id===selectedId)??null,[data,selectedId])
  // BD feedback group is independent of the PM/TL-only rework context.
  const bdReviewItems=useMemo(()=>bdFeedbackReviewItems(selected,user?.id),[selected,user?.id])
  const canBulkDeliver = user?.role==='employee' && selected?.my_roles.includes('team_leader') === true && !selected.my_roles.includes('project_manager')
  const approvedChangeDelivery=useMemo(()=>canBulkDeliver?approvedChangeDeliveryGroup(selected,user?.id):null,[selected,user?.id,canBulkDeliver])
  // Final delivery retains its existing per-package Team Lead ownership check.
  const bulkFinalItemIds=useMemo(()=>new Set((selected?.packages??[])
    .filter(p=>p.my_roles.includes('team_leader'))
    .flatMap(p=>(p.items??[]).map(i=>i.work_package_item_id))),[selected])
  const bdReviewCycleId=selected?.bd_review_cycle_id
  const bdReviewCycleNumber=selected?.packages.find(p=>(p.client_feedback_rework===true||p.approved_change_request_execution===true)&&p.rework_cycle_id===bdReviewCycleId)?.rework_cycle_number
  const additionalReviewBlock=selected?.packages.some(p=>p.approved_change_request_execution===true&&p.rework_cycle_id===bdReviewCycleId)===true
  // One CLD master workbook imports MARCENA rows as SEPARATE work packages.
  // Group by authoritative import_source (not package ID), so 32 file rows
  // receive ONE block toolbar. Other area/package workflows remain unchanged.
  const cldGroups = useMemo(() => {
    const grouped = new Map<string, ActivityItem[]>()
    for (const pkg of selected?.packages ?? []) {
      if (pkg.lot_batch !== 'CLD_IMPORT' || !pkg.package_code.startsWith('CENTRELINE_M_') || pkg.rework_cycle_id) continue
      for (const item of pkg.items ?? []) {
        if (item.is_active === false || (item.qc_user_id !== user?.id && item.qa_user_id !== user?.id)) continue
        const source = (item as ActivityItem & { import_source?: string | null }).import_source ?? ''
        const list = grouped.get(source) ?? []
        list.push(item)
        grouped.set(source, list)
      }
    }
    return [...grouped.entries()].map(([source, items]) => ({ source, items }))
  }, [selected, user?.id])


  // Assigned Team Lead only: source-grouped Ready for Delivery actions. Unlike the
  // reviewer toolbar above, this includes all QA-passed CLD packages in the
  // imported source. The existing per-file readiness buttons remain below.
  const cldDeliveryGroups = useMemo(() => {
    const grouped = new Map<string, ActivityItem[]>()
    if (!selected || !canBulkDeliver) return []
    for (const pkg of selected.packages) {
      if (pkg.lot_batch !== 'CLD_IMPORT' || !pkg.package_code.startsWith('CENTRELINE_M_') || pkg.rework_cycle_id) continue
      for (const item of pkg.items ?? []) {
        if (item.is_active === false) continue
        const source = (item as ActivityItem & { import_source?: string | null }).import_source
        if (!source) continue // Avoid accidentally mixing CLD imports with unknown source.
        const list = grouped.get(source) ?? []
        list.push(item)
        grouped.set(source, list)
      }
    }
    return [...grouped.entries()].map(([source, items]) => ({ source, items }))
  }, [selected, canBulkDeliver])

  function currentTeam(project:Project):TeamDraft{return {
    team_leader_user_id:String(project.members?.find(m=>m.member_role==='team_leader')?.user_id??''),
    production_user_ids:(project.members??[]).filter(m=>m.member_role==='production').map(m=>m.user_id),
    qc_user_ids:(project.members??[]).filter(m=>m.member_role==='qc').map(m=>m.user_id),
    qa_user_ids:(project.members??[]).filter(m=>m.member_role==='qa').map(m=>m.user_id),
  }}
  function draftFor(project:Project){return teamDrafts[project.project_id]??currentTeam(project)}
  function patchTeam(project:Project,patch:Partial<TeamDraft>){setTeamDrafts(current=>({...current,[project.project_id]:{...draftFor(project),...patch}}))}
  function toggleTeam(project:Project,key:'production_user_ids'|'qc_user_ids'|'qa_user_ids',id:number){const d=draftFor(project);const arr=d[key];patchTeam(project,{[key]:arr.includes(id)?arr.filter(v=>v!==id):[...arr,id]} as Partial<TeamDraft>)}

  function projectionFor(project:Project):ProjectionDraft {
    return projectionDrafts[project.project_id] ?? emptyProjection
  }

  function patchProjection(project:Project, patch:Partial<ProjectionDraft>){
    setProjectionDrafts(prev=>({
      ...prev,
      [project.project_id]:{
        ...(prev[project.project_id] ?? emptyProjection),
        ...patch
      }
    }))
  }

  function projectionPanel(project:Project){
    const v=projectionFor(project)
    const team=draftFor(project)

    const uniqueEmployees=new Set([
      ...team.production_user_ids,
      ...team.qc_user_ids,
      ...team.qa_user_ids
    ])

    uniqueEmployees.delete(Number(team.team_leader_user_id))

    const total=v.estimation_mode==='total'
      ? Number(v.estimated_total_hours || 0)
      : Number(v.production_hours || 0)
        + Number(v.qc_hours || 0)
        + Number(v.qa_hours || 0)

    const capacity=uniqueEmployees.size * Number(v.daily_working_hours || 0)

    return <div style={{
      marginTop:16,
      marginBottom:16,
      padding:18,
      border:'1px solid #b6c9ef',
      borderRadius:12,
      background:'#f5f8ff'
    }}>
      <div style={{
        display:'flex',
        justifyContent:'space-between',
        alignItems:'center',
        gap:12
      }}>
        <div>
          <span className="operations-kicker">
            PROJECT ESTIMATION
          </span>
          <h2 style={{margin:'5px 0',color:'#123b75'}}>
            Projections
          </h2>
          <p style={{fontSize:12,margin:'5px 0'}}>
            Estimate the approximate working hours before assigning the team.
          </p>
        </div>
        <span className="operations-status">Optional</span>
      </div>

      <label className="operations-check" style={{marginTop:12}}>
        <input
          type="checkbox"
          checked={v.enabled}
          onChange={e=>patchProjection(project,{enabled:e.target.checked})}
        />
        <span><strong>Enable Projections</strong></span>
      </label>

      {v.enabled&&<>
        <div className="operations-form-grid" style={{marginTop:14}}>
          <label className="operations-field">
            <span>Estimation Method</span>
            <select
              value={v.estimation_mode}
              onChange={e=>patchProjection(project,{
                estimation_mode:e.target.value as ProjectionDraft['estimation_mode']
              })}
            >
              <option value="total">Total Project Hours</option>
              <option value="role_wise">Role-wise Hours</option>
            </select>
          </label>

          {v.estimation_mode==='total'
            ? <label className="operations-field">
                <span>Estimated Total Project Hours</span>
                <input
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={v.estimated_total_hours}
                  onChange={e=>patchProjection(project,{
                    estimated_total_hours:e.target.value
                  })}
                  placeholder="Enter estimated hours"
                />
              </label>
            : <>
                {([
                  ['production_hours','Production Hours'],
                  ['qc_hours','QC Hours'],
                  ['qa_hours','QA Hours']
                ] as const).map(([key,title])=>
                  <label className="operations-field" key={key}>
                    <span>{title}</span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={v[key]}
                      onChange={e=>patchProjection(project,{
                        [key]:e.target.value
                      })}
                      placeholder="0"
                    />
                  </label>
                )}
              </>
          }

          <label className="operations-field">
            <span>Available Hours per Employee / Day</span>
            <input
              type="number"
              min="0.01"
              max="24"
              step="0.25"
              value={v.daily_working_hours}
              onChange={e=>patchProjection(project,{
                daily_working_hours:e.target.value
              })}
            />
          </label>

          <label className="operations-field">
            <span>Revision Remarks (Optional)</span>
            <input
              value={v.revision_reason}
              maxLength={1000}
              onChange={e=>patchProjection(project,{
                revision_reason:e.target.value
              })}
              placeholder="Optional remarks"
            />
          </label>
        </div>

        <div style={{
          display:'grid',
          gridTemplateColumns:'repeat(auto-fit,minmax(150px,1fr))',
          gap:12,
          marginTop:16
        }}>
          {[
            ['Total Projected Hours',total.toFixed(2)+' hrs'],
            ['Selected Working Employees',String(uniqueEmployees.size)],
            ['Daily Team Capacity',capacity.toFixed(2)+' hrs'],
            ['Basic Capacity Estimate',
              capacity>0?(total/capacity).toFixed(2)+' days':'Unavailable']
          ].map(([title,value])=>
            <div key={title} style={{
              background:'#ffffff',
              border:'1px solid #d7e2f3',
              borderRadius:8,
              padding:12
            }}>
              <small style={{color:'#526987'}}>{title}</small>
              <div style={{
                fontSize:20,
                fontWeight:700,
                color:'#123b75',
                marginTop:5
              }}>{value}</div>
            </div>
          )}
        </div>

        <p style={{fontSize:12,marginTop:12,color:'#526987'}}>
          The capacity estimate is approximate.
          The backend calculates the expected completion date
          using the existing HR calendar and project workflow when saved.
        </p>
      </>}
    </div>
  }

  async function saveTeam(project:Project){
    const d=draftFor(project);if(!d.team_leader_user_id||!d.production_user_ids.length||!d.qc_user_ids.length||!d.qa_user_ids.length){setError('Select exactly one Team Lead and at least one Production, QC and QA employee.');return}
    setBusy(true);setError('');setNotice('')
    try{await apiFetch(`/operations/workflow/ortho/projects/${project.project_id}/team`,{method:'POST',body:JSON.stringify({
      ...d,
      team_leader_user_id:Number(d.team_leader_user_id),
      ...(projectionFor(project).enabled?{
        projection:{
          estimation_mode:projectionFor(project).estimation_mode,
          daily_working_hours:Number(projectionFor(project).daily_working_hours),
          revision_reason:projectionFor(project).revision_reason.trim()||null,
          ...(projectionFor(project).estimation_mode==='total'?{
            estimated_total_hours:Number(projectionFor(project).estimated_total_hours)
          }:{
            production_hours:Number(projectionFor(project).production_hours||0),
            qc_hours:Number(projectionFor(project).qc_hours||0),
            qa_hours:Number(projectionFor(project).qa_hours||0)
          })
        }
      }:{})
    })});setNotice('Project team saved. Every selected employee was notified by ERP notification and email.');load()}
    catch(e){setError(e instanceof Error?e.message:'Unable to save team')}finally{setBusy(false)}
  }

  async function confirmReworkTeam(project:Project){
    const rw=project.rework;if(!rw)return
    const mode=reworkMode[project.project_id]??'reuse';const d=draftFor(project)
    if(mode==='adjust'&&(!d.team_leader_user_id||!d.production_user_ids.length||!d.qc_user_ids.length||!d.qa_user_ids.length)){setError('Select exactly one Team Lead and at least one Production, QC and QA employee.');return}
    setBusy(true);setError('');setNotice('')
    const remarks=reworkRemarks[project.project_id]?.trim()||null
    try{await apiFetch(`/operations/workflow/ortho/rework-cycles/${rw.cycle_id}/team`,{method:'POST',body:JSON.stringify(mode==='reuse'?{mode,remarks}:{mode,remarks,team_leader_user_id:Number(d.team_leader_user_id),production_user_ids:d.production_user_ids,qc_user_ids:d.qc_user_ids,qa_user_ids:d.qa_user_ids})});setNotice(`Rework Cycle ${rw.cycle_number} team confirmed. The Team Lead was notified to allocate the rework Area / Code / Quantity / Target Date.`);load()}
    catch(err){setError(err instanceof Error?err.message:'Unable to confirm the rework team')}finally{setBusy(false)}
  }

  // Derived state of the Team Lead rework form. Reuse team: the source package's Code / Area / unit / assignees are carried
  // forward (locked unless a justified correction is requested). Adjusted team: nothing is forced, everything is manual.
  function reworkForm(rw:Rework){
    const reuse=rw.team_mode==='reuse';const sources=rw.original_packages
    const alreadyAllocated=new Set((selected?.packages??[]).filter(p=>p.rework_cycle_id===rw.cycle_id&&p.rework_of_package_id!=null).map(p=>p.rework_of_package_id))
    const available=sources.filter(p=>!alreadyAllocated.has(p.id))
    const sourceId=reworkAllocation.rework_of_package_id
    const source=available.find(p=>String(p.id)===sourceId)??null
    const locked=reuse&&!!source&&!reworkAllocation.correct
    const idKey={production:'production_user_id',qc:'qc_user_id',qa:'qa_user_id'} as const
    const carried=(role:'production'|'qc'|'qa')=>reuse&&source&&source.carry_forward[role]?String(source[idKey[role]]??''):''
    const sourceRequired=(rw.cycle_type==='CORRECTION_REWORK')||(reuse&&sources.length>0)
    return {reuse,sources,available,alreadyAllocated,source,sourceId,locked,needsSource:sourceRequired&&!source,
      code:locked?source!.package_code:reworkAllocation.package_code,
      area:locked?source!.area_name:reworkAllocation.area_name,
      unit:locked?(source!.quantity_unit||'unit'):reworkAllocation.quantity_unit,
      production:reworkAllocation.production_user_id||carried('production'),
      qc:reworkAllocation.qc_user_id||carried('qc'),
      qa:reworkAllocation.qa_user_id||carried('qa')}
  }

  async function allocateRework(e:FormEvent){
    e.preventDefault();const rw=selected?.rework;if(!selected||!rw)return
    const f=reworkForm(rw)
    if(f.needsSource){setError(f.available.length?'Select an unallocated original work package first.':'All original work packages are already allocated in this rework cycle. Continue setup in the existing rework cards.');return}
    if(f.reuse&&reworkAllocation.correct&&!reworkAllocation.correction_reason.trim()){setError('Enter a correction reason to change the carried-forward Code / Area.');return}
    setBusy(true);setError('');setNotice('')
    try{await apiFetch(`/operations/workflow/ortho/rework-cycles/${rw.cycle_id}/work-packages`,{method:'POST',body:JSON.stringify({rework_of_package_id:f.sourceId?Number(f.sourceId):null,package_code:f.code||null,area_name:f.area||null,quantity:Number(reworkAllocation.quantity),quantity_unit:f.unit||null,target_date:reworkAllocation.target_date,instructions:reworkAllocation.instructions,production_user_id:f.production?Number(f.production):null,qc_user_id:f.qc?Number(f.qc):null,qa_user_id:f.qa?Number(f.qa):null,correction_reason:f.reuse&&reworkAllocation.correct?reworkAllocation.correction_reason.trim():null})});setReworkAllocation(emptyReworkAllocation);setNotice(`Rework work allocated for Cycle ${rw.cycle_number}. Production, QC and QA employees were notified.`);load()}
    catch(err){setError(err instanceof Error?err.message:'Unable to allocate rework work')}finally{setBusy(false)}
  }

  function reworkAllocationPanel(project:Project, legacyOnly=false):ReactNode{
    const rw=project.rework;if(!rw)return null
    if(!legacyOnly&&(rw.client_feedback_rework===true||rw.bulk_file_allocation===true)){
      const bulk=<BDFeedbackBulkAllocation key={rw.cycle_id} project={project} rw={rw} busy={busy} setBusy={setBusy} onAllocated={count=>{load();setNotice(`${count} rework package${count===1?'':'s'} allocated. Assigned employees notified.`)}} onError={message=>{setError(message);setNotice('')}}/>
      if(rw.client_feedback_rework===true)return bulk
      // Additional scope can also describe a new area without a linked original.
      // Keep the existing single-allocation capability, but use the shared bulk UI by default.
      return <>{bulk}<details className="operations-legacy" style={{marginTop:12}}><summary>New area / single-package allocation (optional)</summary>{reworkAllocationPanel(project,true)}</details></>
    }
    const f=reworkForm(rw);const draft=reworkAllocation
    const lockedStyle=f.locked?{background:'#f1f5f9'}:undefined
    const gone=f.source?(['production','qc','qa'] as const).filter(r=>f.reuse&&f.source&&!f.source.carry_forward[r]&&f.source[({production:'production_user_id',qc:'qc_user_id',qa:'qa_user_id'} as const)[r]]):[]
    return <section className="operations-panel"><header><div><span className="operations-kicker">TEAM LEAD · REWORK ALLOCATION · CYCLE #{rw.cycle_number}</span><h2>Allocate Rework Area / Code / Quantity / Target Date</h2><p>{f.reuse?'Reused team: the Code, Area and assignees are carried forward automatically from the original work package. Only the new quantity, target date and instructions are entered.':'Adjusted team: enter the Code and Area for this rework; they are not forced to match the original.'} This creates a NEW rework work package linked to this rework cycle; the original delivered work package is not changed.</p></div></header>
      <form className="operations-form-grid" onSubmit={allocateRework}>
        <label className="operations-field operations-span-2"><span>Original work package {rw.cycle_type==='CORRECTION_REWORK'||(f.reuse&&f.sources.length)?'*':'(optional link)'}</span><select value={f.sourceId} required={rw.cycle_type==='CORRECTION_REWORK'||(f.reuse&&f.sources.length>0)} onChange={e=>{const source=f.sources.find(p=>String(p.id)===e.target.value);setReworkAllocation({...draft,rework_of_package_id:e.target.value,quantity:source?.quantity!=null?String(source.quantity):'',...(f.reuse?{production_user_id:'',qc_user_id:'',qa_user_id:'',correct:false,correction_reason:'',package_code:'',area_name:''}:{})})}}><option value="">{f.needsSource?'Select an available original work package':'Not linked to a specific package'}</option>{f.sources.map(p=><option key={p.id} value={p.id} disabled={f.alreadyAllocated.has(p.id)}>{f.alreadyAllocated.has(p.id)?'✓ Already Allocated · ':''}{p.package_code} · {p.area_name} ({label(p.current_stage)})</option>)}</select></label>
        <label className="operations-field"><span>Code *{f.locked&&' (from original)'}</span><input value={f.code} readOnly={f.locked} style={lockedStyle} onChange={e=>setReworkAllocation({...draft,package_code:e.target.value})} required/></label>
        <label className="operations-field"><span>Area *{f.locked&&' (from original)'}</span><input value={f.area} readOnly={f.locked} style={lockedStyle} onChange={e=>setReworkAllocation({...draft,area_name:e.target.value})} required/></label>
        <label className="operations-field"><span>Quantity *</span><input type="number" step="0.001" min="0.001" value={draft.quantity} onChange={e=>setReworkAllocation({...draft,quantity:e.target.value})} required/></label>
        <label className="operations-field"><span>Unit *</span><input value={f.unit} readOnly={f.locked} style={lockedStyle} onChange={e=>setReworkAllocation({...draft,quantity_unit:e.target.value})} required/></label>
        <label className="operations-field"><span>Target Date *</span><input type="date" value={draft.target_date} onChange={e=>setReworkAllocation({...draft,target_date:e.target.value})} required/></label>
        <label className="operations-field"><span>Production *</span><select value={f.production} onChange={e=>setReworkAllocation({...draft,production_user_id:e.target.value})} required><option value="">Select</option>{tlProduction.map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>
        <label className="operations-field"><span>QC *</span><select value={f.qc} onChange={e=>setReworkAllocation({...draft,qc_user_id:e.target.value})} required><option value="">Select</option>{tlQc.map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>
        <label className="operations-field"><span>QA *</span><select value={f.qa} onChange={e=>setReworkAllocation({...draft,qa_user_id:e.target.value})} required><option value="">Select</option>{tlQa.map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>
        {!!gone.length&&<div className="operations-note operations-span-2">The original {gone.join(' / ').toUpperCase()} assignee is no longer on the team. Select the assignee above.</div>}
        {f.reuse&&f.source&&<label className="operations-check operations-span-2"><input type="checkbox" checked={draft.correct} onChange={e=>setReworkAllocation(e.target.checked?{...draft,correct:true,package_code:f.source!.package_code,area_name:f.source!.area_name,quantity_unit:f.source!.quantity_unit||'unit'}:{...draft,correct:false,correction_reason:'',package_code:'',area_name:''})}/><span>Correct the carried-forward Code / Area / Unit (a written reason is required)</span></label>}
        {f.reuse&&draft.correct&&<label className="operations-field operations-span-2"><span>Correction reason *</span><input value={draft.correction_reason} onChange={e=>setReworkAllocation({...draft,correction_reason:e.target.value})} required/></label>}
        <label className="operations-field operations-span-2"><span>Instructions *</span><textarea value={draft.instructions} onChange={e=>setReworkAllocation({...draft,instructions:e.target.value})} required placeholder="What must be corrected / added in this rework"/></label>
        {f.sources.length>0&&f.available.length===0&&<div className="operations-note operations-span-2" role="status">✓ All original work packages are already allocated in this cycle. Each rework package receives its linked files automatically. New allocation is disabled to prevent duplicate work.</div>}
        <div className="operations-actions operations-span-2"><button className="operations-button" disabled={busy||f.needsSource||(f.sources.length>0&&f.available.length===0)}>Assign Rework Work &amp; Notify</button></div>
      </form></section>
  }

  async function allocate(e:FormEvent){
    e.preventDefault();if(!selected)return;setBusy(true);setError('');setNotice('')
    try{await apiFetch(`/operations/workflow/ortho/projects/${selected.project_id}/work-packages`,{method:'POST',body:JSON.stringify({...allocation,quantity:Number(allocation.quantity),production_user_id:Number(allocation.production_user_id),qc_user_id:Number(allocation.qc_user_id),qa_user_id:Number(allocation.qa_user_id)})});setAllocation(emptyAllocation);setNotice('Area / Code / Quantity allocated. Assigned Production, QC and QA employees were notified.');load()}
    catch(e){setError(e instanceof Error?e.message:'Unable to allocate work')}finally{setBusy(false)}
  }

  async function submitDaily(pkg:Package){
    const d=daily[pkg.id]??emptyDaily;if(d.quantity_completed===''){setError('Enter today\'s completed quantity.');return}
    setBusy(true);setError('');setNotice('')
    try{await apiFetch(`/operations/workflow/ortho/work-packages/${pkg.id}/daily-activity`,{method:'POST',body:JSON.stringify({update_date:localDate(),work_type:d.work_type||'Production',quantity_completed:Number(d.quantity_completed),files_completed:Number(d.files_completed||0),hours_spent:d.hours_spent===''?null:Number(d.hours_spent),status:d.status,blockers:d.blockers||null,remarks:d.remarks||null})});setDaily(v=>({...v,[pkg.id]:emptyDaily}));setNotice(`${pkg.package_code}: daily activity updated.`);load()}
    catch(e){setError(e instanceof Error?e.message:'Unable to update daily activity')}finally{setBusy(false)}
  }

  async function action(path:string,body:unknown,success:string){setBusy(true);setError('');setNotice('');try{await apiFetch(path,{method:'POST',body:body===undefined?undefined:JSON.stringify(body)});setNotice(success);load()}catch(e){setError(e instanceof Error?e.message:'Action failed')}finally{setBusy(false)}}
  async function productionComplete(pkg:Package){if(window.confirm(`Mark ${pkg.package_code} Production complete and send to QC?`))await action(`/operations/workflow/ortho/work-packages/${pkg.id}/production-complete`,{},`${pkg.package_code}: Production completed; Team Lead, PM and QC notified.`)}
  async function review(pkg:Package,kind:'qc'|'qa',decision:'approve'|'reject'){
    const comments=decision==='reject'?window.prompt(`${kind.toUpperCase()} rejection reason / rework instructions (required):`,''):window.prompt(`${kind.toUpperCase()} comments (optional):`,'')
    if(decision==='reject'&&!(comments??'').trim()){setError(`${kind.toUpperCase()} rejection requires comments.`);return}
    if(comments===null&&decision==='approve')return
    await action(`/operations/workflow/ortho/work-packages/${pkg.id}/${kind}`,{decision,comments:comments||null},`${pkg.package_code}: ${kind.toUpperCase()} ${decision==='approve'?'approved':'returned for rework'}.`)
  }
  async function deliver(pkg:Package){const remarks=window.prompt('Delivery remarks / reference (optional):','');if(remarks===null)return;await action(`/operations/workflow/ortho/work-packages/${pkg.id}/deliver`,{remarks:remarks||null},`${pkg.package_code}: marked Delivered.`)}
  async function completeRework(rework:Rework){
    const completion_date=window.prompt('Rework operational completion date (YYYY-MM-DD):',localDate());if(!completion_date)return
    const final_delivery_reference=window.prompt('Corrected delivery reference (optional):','')??'';const remarks=window.prompt('Completion remarks (optional):','')??''
    await action(`/operations/workflow/ortho/rework-cycles/${rework.cycle_id}/complete-operation`,{completion_date,final_delivery_reference:final_delivery_reference||null,remarks:remarks||null},`Rework Cycle #${rework.cycle_number}: Operational Completion recorded. BD can now resubmit to the client.`)
  }
  async function completeProject(project:Project){
    const completion_date=window.prompt('Operational completion date (YYYY-MM-DD):',localDate());if(!completion_date)return
    const final_delivery_reference=window.prompt('Final delivery reference (optional):','')??'';const remarks=window.prompt('Final completion remarks (optional):','')??''
    await action(`/operations/workflow/ortho/projects/${project.project_id}/complete`,{completion_date,final_delivery_reference:final_delivery_reference||null,remarks:remarks||null},`${project.project_code}: Operational Completion recorded. BD and Finance notified for closure.`)
  }

  const departmentLabel=(user?.role&&DEPARTMENT_ROLE_LABELS[user.role])||DEPARTMENT_CODE_LABELS[user?.department_code||'']||'Ortho'
  const tlProduction=selected?uniqMembers(selected.members,'production'):[];const tlQc=selected?uniqMembers(selected.members,'qc'):[];const tlQa=selected?uniqMembers(selected.members,'qa'):[]
  const isEmployeeTracking=user?.role==='employee'

  const portfolio=useMemo(()=>{
    const seed={projects:0,packages:0,production:0,qc:0,qa:0,delivery_ready:0,delivered:0}
    return (data?.projects??[]).reduce((acc,p)=>({
      projects:acc.projects+1,
      packages:acc.packages+(p.summary?.packages||0),
      production:acc.production+(p.summary?.production||0),
      qc:acc.qc+(p.summary?.qc||0),
      qa:acc.qa+(p.summary?.qa||0),
      delivery_ready:acc.delivery_ready+(p.summary?.delivery_ready||0),
      delivered:acc.delivered+(p.summary?.delivered||0),
    }),seed)
  },[data])

  return <div className="operations-page">
    <DashboardHeader variant="ops" icon={Workflow} eyebrow={`${departmentLabel.toUpperCase()} · ASSIGNMENT-BASED OPERATIONS`} title={greeting} description="Operations users see Client ID + Project ID only. PM selects the project team; Team Lead allocates exact work; employees see only the tasks assigned to them." actions={<><Link className="operations-button secondary" to={selected?`/production-tracking?project=${selected.project_id}`:'/production-tracking'}>Production Tracking</Link><button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button></>} summary={<>
      <StatCard icon={ClipboardList} label="Assigned Projects" value={portfolio.projects} note="Projects allocated to this login"/>
      <StatCard icon={Users} label="Work Packages" value={portfolio.packages} tone="blue" note={`${portfolio.production} in production`}/>
      <StatCard icon={ShieldCheck} label="QC / QA Queue" value={portfolio.qc+portfolio.qa} tone="purple" note={`${portfolio.qc} in QC · ${portfolio.qa} in QA`}/>
      <StatCard icon={Truck} label="Delivered" value={portfolio.delivered} tone="green" note={`${portfolio.delivery_ready} ready for delivery`}/>
    </>} meta={<><span className="nk-meta-chip"><Users size={14}/> {departmentLabel} department</span><span className="nk-meta-chip"><Workflow size={14}/> Assignment-based operations</span><span className="nk-meta-chip"><CheckCircle2 size={14}/> Production → QC → QA → Delivery</span></>}/>
    {notice&&<div className="operations-alert success">{notice}</div>}{error&&<div className="operations-alert error">{error}</div>}

    {!data?.projects.length?<section className="operations-panel"><div className="nk-empty"><span className="nk-empty-icon"><ClipboardList size={22}/></span><h3>No work assigned yet</h3><p>Nothing has been allocated to this login yet — Team Lead allocations and saved project teams appear here as soon as they are made.</p><div className="nk-empty-action"><button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button></div></div></section>:<>
      <section className="operations-panel operations-current-project"><div className="operations-current-project-row"><label className="operations-field"><span>Project</span><select value={selectedId??''} onChange={e=>setSelectedId(Number(e.target.value))}>{data.projects.map(p=><option key={p.project_id} value={p.project_id}>{p.project_code} · Client ID {p.client_code||'—'}</option>)}</select></label>{selected&&<div className="operations-current-project-meta"><strong>{selected.project_code}</strong><span>Client ID: {selected.client_code||'—'}</span><span>{selected.start_date||'—'} → {selected.end_date||'—'}</span><span>My Role: {selected.my_roles.map(label).join(', ')||'Read only'}</span><span>Status: {label(selected.workflow_status)}</span>{(selected.can_manage_team||user?.role==='management'||user?.role==='admin')&&<Link className="operations-button secondary" to={`/ortho/project-360/${selected.project_id}`}>Project 360 · Feedback &amp; Chat</Link>}</div>}</div></section>

      {selected&&<section className="stats-grid" style={{gridTemplateColumns:"repeat(auto-fit, minmax(min(100%, 175px), 1fr))"}}>
        <StatCard icon={ClipboardList} label="Work Packages" value={selected.summary.packages}/><StatCard icon={Users} label="Production" value={selected.summary.production}/><StatCard icon={ShieldCheck} label="QC" value={selected.summary.qc} tone="purple"/><StatCard icon={CheckCircle2} label="QA" value={selected.summary.qa} tone="green"/><StatCard icon={Truck} label="Delivered" value={selected.summary.delivered} tone="green"/>
      </section>}

      {selected&&<ProjectProjectionPanel
          key={selected.project_id}
          projectId={selected.project_id}
          monitoring={selected.my_roles.includes('project_manager') || user?.role==='management'}
        />}

      {selected?.rework&&<section className="operations-panel"><header><div><span className="operations-kicker">REWORK CYCLE #{selected.rework.cycle_number}</span><h2>Client / Change Request Rework</h2><p>{selected.rework.cycle_label} on {selected.project_code} · Client ID {selected.client_code||'—'}. This is rework on the existing project, not a new project: the Project Manager, the Project ID and all original work stay unchanged.</p></div><span className="operations-status warning">{label(selected.rework.status)}</span></header>
        <div className="operations-instructions"><strong>Reason for rework:</strong> {selected.rework.reason}{selected.rework.change_request_code&&<> · <strong>Change Request:</strong> {selected.rework.change_request_code}</>}</div>
        {selected.rework.client_feedback&&<div className="operations-instructions"><strong>Client feedback:</strong> {selected.rework.client_feedback}</div>}
        <div className="operations-project-meta"><span>Project Manager: {selected.rework.project_manager_name||'—'}</span><span>Team Lead: {selected.rework.team_leader_name||'—'}</span><span>Original work preserved: {selected.rework.original_packages.map(p=>`${p.package_code} (${label(p.current_stage)})`).join(', ')||'—'}</span></div>
        {selected.rework.can_confirm_team&&<>
          <div className="operations-team-columns"><label className="operations-check"><input type="radio" name={`rework-mode-${selected.project_id}`} checked={(reworkMode[selected.project_id]??'reuse')==='reuse'} onChange={()=>setReworkMode(v=>({...v,[selected.project_id]:'reuse'}))}/><span><strong>Reuse existing team</strong> — Team Lead {selected.members?.find(m=>m.member_role==='team_leader')?.full_name||'—'} · Production {tlProduction.length} · QC {tlQc.length} · QA {tlQa.length}. Code, Area and assignees are carried forward automatically to the Team Lead.</span></label>
            <label className="operations-check"><input type="radio" name={`rework-mode-${selected.project_id}`} checked={reworkMode[selected.project_id]==='adjust'} onChange={()=>setReworkMode(v=>({...v,[selected.project_id]:'adjust'}))}/><span><strong>Adjust rework team</strong> — start from the current team and change members for this rework</span></label></div>
          {reworkMode[selected.project_id]==='adjust'&&<>
            <div className="operations-form-grid"><label className="operations-field"><span>Team Lead *</span><select value={draftFor(selected).team_leader_user_id} onChange={e=>patchTeam(selected,{team_leader_user_id:e.target.value})}><option value="">Select exactly one</option>{data?.employees.map(emp=><option key={emp.id} value={emp.id}>{emp.employee_id?`${emp.employee_id} · `:''}{emp.full_name}</option>)}</select></label></div>
            <div className="operations-team-columns">{(['production_user_ids','qc_user_ids','qa_user_ids'] as const).map(key=><div className="operations-team-box" key={key}><strong>{key.startsWith('production')?'Production Employees':key.startsWith('qc')?'QC Employees':'QA Employees'}</strong>{data?.employees.map(emp=><label className="operations-check" key={emp.id}><input type="checkbox" checked={draftFor(selected)[key].includes(emp.id)} onChange={()=>toggleTeam(selected,key,emp.id)}/><span>{emp.employee_id?`${emp.employee_id} · `:''}{emp.full_name}</span></label>)}</div>)}</div>
          </>}
          <label className="operations-field"><span>Remarks (optional)</span><input value={reworkRemarks[selected.project_id]||''} onChange={e=>setReworkRemarks(v=>({...v,[selected.project_id]:e.target.value}))}/></label>
          <div className="operations-actions"><button className="operations-button" disabled={busy} onClick={()=>confirmReworkTeam(selected)}><Send size={15}/> Confirm Rework Team &amp; Start Rework Production</button></div>
        </>}
        {selected.rework.status==='REWORK_OPEN'&&!selected.rework.can_confirm_team&&<div className="operations-note">Waiting for the Project Manager to confirm the rework team.</div>}
        {selected.rework.status==='REWORK_PRODUCTION'&&!selected.rework.can_allocate&&<div className="operations-note">Rework team confirmed. The Team Lead allocates the rework Area / Code / Quantity / Target Date.</div>}
        {(selected.rework.status==='REWORK_QC'||selected.rework.status==='REWORK_QA')&&<div className="operations-note">Rework is in {selected.rework.status==='REWORK_QC'?'QC':'QA'}. It moves forward automatically as the assigned employees complete each step; a rejection sends it back to Production.</div>}
        {selected.rework.status==='REWORK_DELIVERED'&&selected.rework.can_complete_operation&&<>
          <div className="operations-note">The corrected delivery is complete. Confirm Operational Completion so BD can resubmit it to the client.</div>
          <div className="operations-actions"><button className="operations-button success" disabled={busy} onClick={()=>completeRework(selected.rework!)}><CheckCircle2 size={15}/> Complete Rework Operation</button></div>
        </>}
        {selected.rework.status==='REWORK_DELIVERED'&&!selected.rework.can_complete_operation&&<div className="operations-note">{selected.rework.operation_completed?'Operational completion confirmed. Waiting for BD to resubmit it to the client.':'The corrected delivery is complete. Waiting for the Project Manager to confirm Operational Completion.'}</div>}
      </section>}

      {selected?.rework?.can_allocate&&(()=>{const f=reworkForm(selected.rework!);const allDone=f.sources.length>0&&f.available.length===0;return allDone?<section className="operations-panel"><details><summary>✓ All {f.sources.length} original packages are allocated to this rework cycle — allocation form (disabled)</summary>{reworkAllocationPanel(selected)}</details></section>:reworkAllocationPanel(selected)})()}

      {selected?.can_manage_team&&<section className="operations-panel"><header><div><span className="operations-kicker">PROJECT MANAGER · TEAM SELECTION</span><h2>Exactly One Team Lead + Multiple Production / QC / QA</h2><p>The Team Lead may also be selected in Production, QC and/or QA. Team selection does not allocate Area/Code work; the Team Lead performs that next.</p></div></header>
        <div className="operations-form-grid"><label className="operations-field"><span>Team Lead *</span><select value={draftFor(selected).team_leader_user_id} onChange={e=>patchTeam(selected,{team_leader_user_id:e.target.value})}><option value="">Select exactly one</option>{data.employees.map(emp=><option key={emp.id} value={emp.id}>{emp.employee_id?`${emp.employee_id} · `:''}{emp.full_name}</option>)}</select></label></div>
        <div className="operations-team-columns">{(['production_user_ids','qc_user_ids','qa_user_ids'] as const).map(key=><div className="operations-team-box" key={key}><strong>{key.startsWith('production')?'Production Employees':key.startsWith('qc')?'QC Employees':'QA Employees'}</strong>{data.employees.map(emp=><label className="operations-check" key={emp.id}><input type="checkbox" checked={draftFor(selected)[key].includes(emp.id)} onChange={()=>toggleTeam(selected,key,emp.id)}/><span>{emp.employee_id?`${emp.employee_id} · `:''}{emp.full_name}</span></label>)}</div>)}</div>
        {projectionPanel(selected)}
        <div className="operations-actions"><button className="operations-button" disabled={busy} onClick={()=>saveTeam(selected)}><Send size={15}/> Save & Notify Team</button></div>
      </section>}

      {selected&&(selected.can_allocate_work||selected.can_manage_team)&&<>
        <MasterImportPanel projectId={selected.project_id} onImported={load}/>
        <ImportedAllocationPanel projectId={selected.project_id} onAssigned={load}/>
      </>}

      {selected?.can_allocate_work&&<section className="operations-panel operations-legacy"><details><summary>Legacy manual allocation — work packages without an imported file master</summary>
      <header><div><span className="operations-kicker">TEAM LEAD · LEGACY WORK ALLOCATION</span><h2>Allocate Area / Code / Quantity / Target Date</h2><p>Kept for existing projects that do not use the imported work file master. Each dropdown contains only employees selected by the Project Manager for that exact role.</p></div></header><form className="operations-form-grid" onSubmit={allocate}>
        <label className="operations-field"><span>Code *</span><input value={allocation.package_code} onChange={e=>setAllocation({...allocation,package_code:e.target.value})} required placeholder="DX20-24730"/></label>
        <label className="operations-field"><span>Area *</span><input value={allocation.area_name} onChange={e=>setAllocation({...allocation,area_name:e.target.value})} required placeholder="Murlo"/></label>
        <label className="operations-field"><span>Quantity *</span><input type="number" step="0.001" min="0.001" value={allocation.quantity} onChange={e=>setAllocation({...allocation,quantity:e.target.value})} required/></label>
        <label className="operations-field"><span>Unit *</span><input value={allocation.quantity_unit} onChange={e=>setAllocation({...allocation,quantity_unit:e.target.value})} required/></label>
        <label className="operations-field"><span>Target Date *</span><input type="date" value={allocation.target_date} onChange={e=>setAllocation({...allocation,target_date:e.target.value})} required/></label>
        <label className="operations-field"><span>Production *</span><select value={allocation.production_user_id} onChange={e=>setAllocation({...allocation,production_user_id:e.target.value})} required><option value="">Select</option>{tlProduction.map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>
        <label className="operations-field"><span>QC *</span><select value={allocation.qc_user_id} onChange={e=>setAllocation({...allocation,qc_user_id:e.target.value})} required><option value="">Select</option>{tlQc.map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>
        <label className="operations-field"><span>QA *</span><select value={allocation.qa_user_id} onChange={e=>setAllocation({...allocation,qa_user_id:e.target.value})} required><option value="">Select</option>{tlQa.map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>
        <label className="operations-field operations-span-2"><span>Instructions *</span><textarea value={allocation.instructions} onChange={e=>setAllocation({...allocation,instructions:e.target.value})} required placeholder="Work instructions for the assigned Production/QC/QA employees"/></label>
        <div className="operations-actions operations-span-2"><button className="operations-button" disabled={busy}>Assign Work & Notify</button></div>
      </form></details></section>}

      {selected&&selected.my_roles?.includes('project_manager')&&<PMBillingBasisPanel projectId={selected.project_id} projectCode={selected.project_code}/>}

      {selected&&selected.can_complete_project&&<section className="operations-panel"><header><div><span className="operations-kicker">PROJECT OPERATIONAL COMPLETION</span><h2>PM operational completion</h2><p>Technical completion only. Client feedback, invoicing, payment and Finance closure remain separate lifecycle stages and are never triggered here.</p></div></header>
        <div className="operations-project-meta"><span>Production %: {selected.summary.production_progress_percent??0}%</span><span>Workflow %: {selected.summary.workflow_progress_percent??0}%</span><span>Packages: {selected.summary.packages}</span><span>Delivered: {selected.summary.delivered}</span><span>Outstanding rework: {selected.packages.filter(p=>p.rework_cycle_id&&p.current_stage!=='delivered').length}</span></div>
        <div className="operations-actions"><button className="operations-button success" disabled={busy} onClick={()=>completeProject(selected)}><CheckCircle2 size={15}/> Complete Operational Project</button></div>
      </section>}

      {selected&&<section className="operations-panel"><header><div><span className="operations-kicker">ASSIGNMENT TRACKER</span><h2>{selected.can_manage_team||selected.can_allocate_work?'Project Work Packages':'My Exact Assigned Work'}</h2><p>Daily progress is calculated from activity entries. Cumulative quantity and progress percentage cannot be manually overwritten.</p></div>{selected.can_complete_project&&<button className="operations-button success" disabled={busy} onClick={()=>completeProject(selected)}><CheckCircle2 size={15}/> Complete Project</button>}</header>
        {cldDeliveryGroups.map(group => <CLDGroupDeliveryControls key={`delivery-${group.source}`} projectId={selected.project_id} sourceName={group.source} items={group.items} finalDeliveryItemIds={bulkFinalItemIds} onChanged={load} />)}
        {approvedChangeDelivery&&<CLDGroupDeliveryControls key={`approved-delivery-${selected.project_id}-${approvedChangeDelivery.cycleId}`} projectId={selected.project_id} sourceName={null} title={`Approved Change Request Cycle #${approvedChangeDelivery.cycleNumber} — ${approvedChangeDelivery.total} file(s)`} reworkCycleId={approvedChangeDelivery.cycleId} items={approvedChangeDelivery.items} finalDeliveryItemIds={bulkFinalItemIds} onChanged={load} />}
        {cldGroups.map(group => <CLDGroupReviewControls key={group.source} projectId={selected.project_id} sourceName={group.source || null} items={group.items} myUserId={user?.id??0} onChanged={load} />)}
        {bdReviewCycleId!=null&&bdReviewItems.length>0&&<CLDGroupReviewControls key={`bd-review-${selected.project_id}-${bdReviewCycleId}-${user?.id}`} projectId={selected.project_id} sourceName={null} title={`${additionalReviewBlock?'Approved Change Request':'Client Rework'} Cycle #${bdReviewCycleNumber??bdReviewCycleId} — ${bdReviewItems.length} assigned file(s)`} reworkCycleId={bdReviewCycleId} items={bdReviewItems} myUserId={user?.id??0} onChanged={load} />}
        {!selected.packages.length?<div className="nk-empty"><span className="nk-empty-icon"><ClipboardList size={22}/></span><h3>No work packages allocated yet</h3><p>This project has no assigned work packages yet — the Team Lead's Area / Code / Quantity allocations appear here.</p><div className="nk-empty-action"><button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button></div></div>:(()=>{const renderPkg=(pkg:Package)=>{
          const d=daily[pkg.id]??emptyDaily
          const completedPackage = isEmployeeTracking &&
            (pkg.delivered === true || pkg.current_stage === 'delivered') &&
            (!pkg.has_items || (!!pkg.items?.length && pkg.items.every(it =>
              it.production_status === 'completed' && it.qc_status === 'passed' && it.qa_status === 'passed' &&
              !it.production_rework_pending
            )))
          // Share only the execution UI; correction-specific team/allocation/delivery groups stay separate.
          const legacyHistoryStarted = !!pkg.daily_updates.length || !!pkg.review_history.length || pkg.current_stage !== 'not_started'
          const isAdditionalScope = pkg.approved_change_request_execution === true && (pkg.has_items || !legacyHistoryStarted)
          const isFeedbackRework = pkg.client_feedback_rework === true || isAdditionalScope
          // Client-feedback rework cards behave exactly like fresh project cards: always expanded.
          const showPackageDetails = isFeedbackRework ? true : (!completedPackage || !!expandedDeliveredPackages[pkg.id])
          // The cycle-level "Entire Block" QC/QA bar replaces the per-card bulk bar (same as fresh CLD blocks).
          const cycleBlockShown = isAdditionalScope || (isFeedbackRework && (bdReviewCycleId!=null && pkg.rework_cycle_id===bdReviewCycleId && bdReviewItems.length>0 || (pkg.client_feedback_rework===true && !!selected.rework)))
          const requireFileTracking = isFeedbackRework && (pkg.has_items || !legacyHistoryStarted)
          return <article className="operations-daily-card" key={pkg.id}>
          <div className="operations-daily-heading"><div><span className="operations-kicker">{pkg.package_code}</span><h3>{pkg.area_name}</h3><div className="operations-project-meta"><span>Project: {selected.project_code}</span><span>Client ID: {selected.client_code||'—'}</span><span>My Role: {pkg.my_roles.map(label).join(', ')||'Monitoring'}</span><span>Completed: {pkg.cumulative_completed} {pkg.quantity_unit}</span><span>Time Taken: {(() => { const seconds = (pkg.items ?? []).reduce((sum, it) => sum + (pkg.my_roles.includes('production') ? (it.production_duration_seconds ?? 0) : pkg.my_roles.includes('qc') ? (it.qc_duration_seconds ?? 0) : pkg.my_roles.includes('qa') ? (it.qa_duration_seconds ?? 0) : 0), 0); return seconds > 0 ? `${String(Math.floor(seconds / 3600)).padStart(2, '0')}h ${String(Math.floor((seconds % 3600) / 60)).padStart(2, '0')}m ${String(Math.floor(seconds % 60)).padStart(2, '0')}s` : '—'; })()}</span></div></div><div><span className="operations-status">{label(pkg.display_stage ?? pkg.current_stage)}</span>{!isFeedbackRework&&completedPackage&&<button type="button" className="operations-button secondary" style={{marginLeft:8,padding:'6px 10px'}} aria-label={`${showPackageDetails?'Hide':'Show'} completed work for ${pkg.area_name}`} aria-expanded={showPackageDetails} onClick={()=>setExpandedDeliveredPackages(prev=>({...prev,[pkg.id]:!prev[pkg.id]}))}>{showPackageDetails?<><EyeOff size={16}/> Hide</>:<><Eye size={16}/> View</>}</button>}</div></div>
          {showPackageDetails&&<>
          {pkg.has_items && !!pkg.items?.length && !(pkg.lot_batch === 'CLD_IMPORT' && pkg.package_code.startsWith('CENTRELINE_M_') && !pkg.rework_cycle_id) && !cycleBlockShown && <AssignmentReviewControls packageId={pkg.id} items={pkg.items} myUserId={user?.id??0} onChanged={load} />}
          {pkg.instructions&&<div className="operations-instructions"><strong>Instructions:</strong> {pkg.instructions}</div>}
          {isFeedbackRework&&!pkg.has_items&&!legacyHistoryStarted&&<div className="operations-note" role="status">{isAdditionalScope?'Preparing file tracking from the approved allocation. The assigned Team Lead must open this project for older unstarted packages.':"Preparing this rework package's existing original files automatically. If file initialization fails, the error appears above; no files are invented."}</div>}
          {isFeedbackRework&&!pkg.has_items&&legacyHistoryStarted&&<div className="operations-instructions" role="status"><strong>Existing rework history preserved.</strong> This package has already started on the older workflow; it will not be converted automatically.</div>}
          <div className="operations-progress"><span style={{width:`${Math.min(100,pkg.progress_percent)}%`}}/></div><div className="operations-project-meta"><span>Assigned: {pkg.quantity??'—'} {pkg.quantity_unit}</span><span>Completed: {pkg.cumulative_completed} {pkg.quantity_unit}</span><span>Remaining: {pkg.remaining_quantity} {pkg.quantity_unit}</span><span>Progress: {pkg.progress_percent}%</span><span>Files: {pkg.has_items?(pkg.files_expected??0):pkg.files_completed}</span>{pkg.has_items&&<span>Completed Files: {pkg.files_production_done??0} of {pkg.files_expected??0}</span>}</div>
          {pkg.has_items
            ? <div className="operations-project-meta">
                <span>Production: {(pkg.item_assignees?.production??[]).map(u=>u.full_name).filter(Boolean).join(', ')||'—'}</span>
                <span>QC: {(pkg.item_assignees?.qc??[]).map(u=>u.full_name).filter(Boolean).join(', ')||'—'}</span>
                <span>QA: {(pkg.item_assignees?.qa??[]).map(u=>u.full_name).filter(Boolean).join(', ')||'—'}</span>
              </div>
            : pkg.assignments&&<div className="operations-project-meta"><span>Production: {pkg.assignments.production?.full_name||'—'}</span><span>QC: {pkg.assignments.qc?.full_name||'—'}</span><span>QA: {pkg.assignments.qa?.full_name||'—'}</span></div>}
          {pkg.has_items&&!!pkg.items?.length&&<div className="operations-item-list"><strong>Assigned Files</strong>
            {pkg.items.map(it=><div className="operations-item-block" key={it.work_package_item_id}>
              <div className="operations-item-row">
                <span><strong>{it.item_number}</strong>{it.item_name?` — ${it.item_name}`:''}</span>
                <span>Planned: {it.planned_quantity??'—'} {it.planned_unit||''}</span>
                <span>Supply: {it.supply_date||'—'}</span>
                <span>Prod target: {it.production_target_date||'—'}</span>
                <span className="operations-status">{label(it.production_status)}</span>
                <span className="operations-status">QC: {label(it.qc_status)}</span>
                <span className="operations-status">QA: {label(it.qa_status)}</span>
              </div>
              <ItemStageActivityControls
                item={it}
                myUserId={user?.id??0}
                siblings={(pkg.items??[]).map(s=>({work_package_item_id:s.work_package_item_id,item_number:s.item_number}))}
                onChanged={load}
                compact
              />
            </div>)}
            <div className="operations-actions"><Link className="operations-button secondary" to={`/production-tracking?project=${selected.project_id}`}>Open Production Tracking</Link></div>
          </div>}
          {pkg.has_items&&(selected.can_allocate_work||selected.can_manage_team||(isAdditionalScope&&!!selected.rework&&selected.rework.cycle_id===pkg.rework_cycle_id&&(selected.my_roles.includes('project_manager')||selected.my_roles.includes('team_leader'))))&&<div className="operations-readiness">
            <strong>Delivery readiness: </strong>
            {(() => {
              const total=pkg.files_expected??0
              const qaPassed=pkg.files_qa_passed??0
              const eligible=pkg.ready_eligible??(total>0&&qaPassed===total)
              const confirmed=!!pkg.ready_for_delivery
              const delivered=!!pkg.delivered
              return <>
                <span className={`operations-status ${delivered||confirmed?'success':eligible?'success':'warning'}`}>
                  {delivered?'DELIVERED':confirmed?'READY CONFIRMED':eligible?'READY FOR DELIVERY':'NOT READY FOR DELIVERY'}
                </span>
                <span>Total files: {total} · Production completed: {pkg.files_production_done??0} · QC passed: {pkg.files_qc_passed??0} · QA passed: {qaPassed}</span>
                {delivered&&<span>Delivered {pkg.delivered_at?pkg.delivered_at.slice(0,16).replace('T',' '):''}</span>}
                {/* Ready is an explicit step; once confirmed it is replaced by the explicit Deliver action. */}
                {eligible&&!confirmed&&!delivered&&<button type="button" className="operations-button success" disabled={busy} onClick={()=>action(`/operations/workflow/ortho/work-packages/${pkg.id}/ready-for-delivery`,undefined,'Ready for Delivery confirmed. The Project Manager was notified.')}>Mark Ready for Delivery</button>}
                
              </>
            })()}
          </div>}
          {pkg.can_daily_activity&&!requireFileTracking&&<div className="operations-daily-form"><label className="operations-field"><span>Work Type / Task</span><input value={d.work_type} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,work_type:e.target.value}}))} placeholder="Production"/></label><label className="operations-field"><span>Today's Quantity *</span><input type="number" min="0" step="0.001" value={d.quantity_completed} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,quantity_completed:e.target.value}}))}/></label><label className="operations-field"><span>Files Completed</span><input type="number" min="0" value={d.files_completed} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,files_completed:e.target.value}}))}/></label><label className="operations-field"><span>Hours</span><input type="number" min="0" step="0.25" value={d.hours_spent} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,hours_spent:e.target.value}}))}/></label><label className="operations-field"><span>Status</span><select value={d.status} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,status:e.target.value}}))}><option value="on_track">On Track</option><option value="at_risk">At Risk</option><option value="blocked">Blocked</option><option value="completed">Completed</option></select></label><label className="operations-field"><span>Issue / Blocker</span><input value={d.blockers} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,blockers:e.target.value}}))}/></label><label className="operations-field"><span>Remarks</span><input value={d.remarks} onChange={e=>setDaily(v=>({...v,[pkg.id]:{...d,remarks:e.target.value}}))}/></label><div className="operations-actions"><button type="button" className="operations-button" disabled={busy} onClick={()=>submitDaily(pkg)}>Update Daily Activity</button>{pkg.can_complete_production&&<button type="button" className="operations-button success" disabled={busy} onClick={()=>productionComplete(pkg)}>Complete Production</button>}</div></div>}
          <div className="operations-actions">{!pkg.has_items&&!requireFileTracking&&pkg.can_qc&&<><button className="operations-button success" disabled={busy} onClick={()=>review(pkg,'qc','approve')}>QC Approve → QA</button><button className="operations-button danger" disabled={busy} onClick={()=>review(pkg,'qc','reject')}>QC Reject → Rework</button></>}{!pkg.has_items&&!requireFileTracking&&pkg.can_qa&&<><button className="operations-button success" disabled={busy} onClick={()=>review(pkg,'qa','approve')}>QA Approve → Delivery</button><button className="operations-button danger" disabled={busy} onClick={()=>review(pkg,'qa','reject')}>QA Reject → Rework</button></>}{pkg.can_deliver&&(!requireFileTracking||isAdditionalScope)&&<button className="operations-button success" disabled={busy} onClick={()=>deliver(pkg)}><Truck size={15}/> Mark Delivered</button>}</div>
          {!!pkg.daily_updates.length&&<div className="operations-daily-history"><strong>Daily Activity</strong>{pkg.daily_updates.slice().reverse().map(row=><div key={row.id}><span>{row.update_date} · {row.work_type||'Production'} · {row.quantity_completed} {pkg.quantity_unit} · {row.files_completed} files · {row.hours_spent??0} h · {label(row.status)}</span><small>{row.blockers?`Blocker: ${row.blockers} · `:''}{row.remarks||''}</small></div>)}</div>}
          {!!pkg.review_history.length&&<div className="operations-review-history"><strong>QC / QA History:</strong> {pkg.review_history.map((r,i)=><span key={`${r.review_type}-${r.attempt_no}-${i}`}> {r.review_type.toUpperCase()} #{r.attempt_no} {label(r.decision)}{r.comments?` — ${r.comments}`:''};</span>)}</div>}
          </>}
        </article>}
        const fbPkgs=selected.packages.filter(p=>p.client_feedback_rework===true)
        if(!fbPkgs.length)return <div className="operations-daily-list">{selected.packages.map(renderPkg)}</div>
        const originals=selected.packages.filter(p=>!p.rework_cycle_id&&(p.delivered===true||p.current_stage==='delivered'))
        const originalIds=new Set(originals.map(p=>p.id))
        const active=selected.packages.filter(p=>!originalIds.has(p.id))
        const live=fbPkgs.flatMap(p=>(p.items??[]).filter(i=>i.is_active!==false))
        const awaiting={prod:live.filter(i=>i.production_status!=='completed').length,qc:live.filter(i=>i.production_status==='completed'&&i.qc_status!=='passed').length,qa:live.filter(i=>i.qc_status==='passed'&&i.qa_status!=='passed').length,del:fbPkgs.filter(p=>!(p.delivered||p.current_stage==='delivered')).length}
        const rw=selected.rework
        const cycleDeliveryItems=fbPkgs.filter(p=>p.rework_cycle_id===rw?.cycle_id).flatMap(p=>(p.items??[]).filter(i=>i.is_active!==false))
        return <>
          <div className="operations-instructions"><strong>Client Rework{rw?` · Cycle #${rw.cycle_number}`:''}</strong> · Project {selected.project_code} · Client ID {selected.client_code||'—'}{(rw?.client_feedback||rw?.reason)?<> · Reason: {rw?.client_feedback||rw?.reason}</>:null}
            <div className="operations-project-meta"><span>Team Lead: {rw?.team_leader_name||'—'}</span><span>Allocated packages: {fbPkgs.length}</span><span>Files awaiting Production: {awaiting.prod}</span><span>QC: {awaiting.qc}</span><span>QA: {awaiting.qa}</span><span>Delivery: {awaiting.del} pkg</span>{rw&&<span>Status: {label(rw.status)}</span>}</div>
            <small>Production at 100% does not mean the rework cycle is complete — QC, QA and Delivery are still required.</small></div>
          {rw&&rw.cycle_type!=='APPROVED_CHANGE_REQUEST'&&canBulkDeliver&&rw.team_leader_id===user?.id&&<CLDGroupDeliveryControls projectId={selected.project_id} sourceName={null} title={`Client Rework Cycle #${rw.cycle_number} — ${cycleDeliveryItems.length} file(s)`} reworkCycleId={rw.cycle_id} items={cycleDeliveryItems} finalDeliveryItemIds={bulkFinalItemIds} onChanged={load} />}
          <div className="operations-daily-list">{active.map(renderPkg)}</div>
          {!!originals.length&&<details className="operations-legacy" style={{marginTop:12}}><summary><strong>Original Delivered Work ({originals.length}) — read-only history</strong></summary><div className="operations-daily-list">{originals.map(renderPkg)}</div></details>}
        </>
      })()}
      </section>}
    </>}
  </div>
}

// BD feedback only: single or multiple original packages, one atomic request.
function BDFeedbackBulkAllocation({project,rw,busy,setBusy,onAllocated,onError}:{project:Project;rw:Rework;busy:boolean;setBusy:(value:boolean)=>void;onAllocated:(count:number)=>void;onError:(message:string)=>void}){
  const [ids,setIds]=useState<number[]>([])
  const [search,setSearch]=useState('')
  const [quantities,setQuantities]=useState<Record<number,string>>({})
  const [date,setDate]=useState('')
  const [instructions,setInstructions]=useState('')
  const [assignees,setAssignees]=useState({production:'',qc:'',qa:''})
  const [singleDetails,setSingleDetails]=useState<{package_code?:string;area_name?:string;quantity_unit?:string;correction_reason:string}>({correction_reason:''})
  const [submittedIds,setSubmittedIds]=useState<number[]>([])
  const allocated=new Set([...submittedIds,...project.packages.filter(p=>p.rework_cycle_id===rw.cycle_id&&p.rework_of_package_id!=null).map(p=>p.rework_of_package_id)])
  const available=rw.original_packages.filter(p=>!allocated.has(p.id)&&p.bd_bulk_ineligible_reason===null)
  const chosen=available.filter(p=>ids.includes(p.id))
  const single=chosen.length===1?chosen[0]:null
  const visible=rw.original_packages.filter(p=>`${p.area_name} ${p.package_code}`.toLowerCase().includes(search.trim().toLowerCase()))
  const eligibleVisible=visible.filter(p=>available.some(a=>a.id===p.id))
  const allVisible=eligibleVisible.length>0&&eligibleVisible.every(p=>ids.includes(p.id))
  const roles=['production','qc','qa'] as const
  const members={production:uniqMembers(project.members,'production'),qc:uniqMembers(project.members,'qc'),qa:uniqMembers(project.members,'qa')}
  const key={production:'production_user_id',qc:'qc_user_id',qa:'qa_user_id'} as const
  const reuse=rw.team_mode==='reuse'
  const qty=(p:ReworkSource)=>quantities[p.id]??(p.quantity==null?'':String(p.quantity))
  const unit=(p:ReworkSource)=>single&&single.id===p.id?(singleDetails.quantity_unit??p.quantity_unit??''):(p.quantity_unit||'')
  const code=single?(singleDetails.package_code??single.package_code):''
  const area=single?(singleDetails.area_name??single.area_name):''
  const edited=!!single&&(code.trim().toLowerCase()!==single.package_code.trim().toLowerCase()||area.trim().toLowerCase()!==single.area_name.trim().toLowerCase()||unit(single)!==(single.quantity_unit||''))
  const resolveAssignee=(p:ReworkSource,role:typeof roles[number])=>{
    const explicit=Number(assignees[role])
    if(explicit&&members[role].some(m=>m.user_id===explicit))return explicit
    if(!assignees[role]&&reuse&&p.carry_forward[role]&&members[role].some(m=>m.user_id===p[key[role]]))return p[key[role]]??null
    if(!assignees[role]&&members[role].length===1)return members[role][0].user_id
    return null
  }
  const totals=new Map<string,number>()
  chosen.forEach(p=>totals.set(unit(p),(totals.get(unit(p))??0)+(Number(qty(p))||0)))
  const valid=chosen.length>0&&chosen.length<=500&&!!date&&!!instructions.trim()&&chosen.every(p=>Number.isFinite(Number(qty(p)))&&Number(qty(p))>0&&!!unit(p).trim()&&roles.every(role=>resolveAssignee(p,role)!=null))&&(!single||!!code.trim()&&!!area.trim())&&(!reuse||!edited||!!singleDetails.correction_reason.trim())
  const changeIds=(next:number[])=>{setIds(next);setSingleDetails({correction_reason:''})}
  async function submit(e:FormEvent){
    e.preventDefault();if(busy||!valid)return
    setBusy(true);onError('')
    try{
      const payload=chosen.map(p=>({rework_of_package_id:p.id,package_code:single?code:p.package_code,area_name:single?area:p.area_name,quantity:Number(qty(p)),quantity_unit:unit(p),target_date:date,instructions:instructions.trim(),production_user_id:resolveAssignee(p,'production'),qc_user_id:resolveAssignee(p,'qc'),qa_user_id:resolveAssignee(p,'qa'),correction_reason:reuse&&edited?singleDetails.correction_reason.trim():null}))
      const result=await apiFetch<{allocated_count:number}>(`/operations/workflow/ortho/rework-cycles/${rw.cycle_id}/work-packages/bulk`,{method:'POST',body:JSON.stringify(payload)})
      setSubmittedIds(prev=>Array.from(new Set([...prev,...chosen.map(p=>p.id)])));changeIds([]);setQuantities({});setInstructions('');onAllocated(result.allocated_count)
    }catch(err){onError(err instanceof Error?err.message:'Unable to allocate the selected rework packages. Refresh before retrying if the connection was interrupted.')}
    finally{setBusy(false)}
  }
  const tableHeaderStyle={textAlign:'left' as const,padding:'10px 12px',whiteSpace:'nowrap' as const,background:'#edf5f5',color:'#27485c',fontSize:11,fontWeight:700,position:'sticky' as const,top:0,zIndex:1}
  const tableCellStyle={padding:'7px 12px',verticalAlign:'middle' as const,borderBottom:'1px solid #dce7ed',fontSize:13}
  const fieldGridStyle={display:'grid',gridTemplateColumns:'repeat(auto-fit,minmax(min(100%, 180px),1fr))',gap:12,alignItems:'start' as const,minWidth:0}
  const selectedHidden=chosen.filter(p=>!visible.some(v=>v.id===p.id)).length
  return <section className="operations-panel"><header><div><span className="operations-kicker">TEAM LEAD · REWORK ALLOCATION · CYCLE #{rw.cycle_number}</span><h2>Allocate Rework Files</h2><p>Select one or multiple original delivered work packages. Each keeps its own code, area, quantity and unit unless corrected below. Assigned files appear automatically in the normal work controls.</p></div></header>
    <form className="operations-form-grid" onSubmit={submit} style={{display:'grid',gridTemplateColumns:'minmax(0,1fr)',gap:14,minWidth:0}}>
      <div style={{display:'grid',gap:10,minWidth:0}}>
        <label className="operations-field"><span>Original Work Packages</span><input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search files or package codes" disabled={busy}/></label>
        <div style={{display:'flex',justifyContent:'space-between',alignItems:'center',flexWrap:'wrap',gap:10,padding:'8px 12px',background:'#f0f7f7',border:'1px solid #d6e4e7',borderRadius:8}}>
          <label className="operations-check" style={{display:'inline-flex',alignItems:'center',gap:8,margin:0}}><input type="checkbox" checked={allVisible} disabled={busy||!eligibleVisible.length} onChange={e=>changeIds(e.target.checked?Array.from(new Set([...ids,...eligibleVisible.map(p=>p.id)])):ids.filter(id=>!eligibleVisible.some(p=>p.id===id)))}/><span>{search.trim()?'Select All Matching Files':'Select All Files'}</span></label>
          <strong>{chosen.length} of {available.length} available selected</strong>
        </div>
        <div style={{maxHeight:400,overflow:'auto',border:'1px solid #d6e4ef',borderRadius:10,minWidth:0}}>
          <table aria-label="Original work packages for client rework" style={{width:'100%',minWidth:880,borderCollapse:'separate',borderSpacing:0,tableLayout:'fixed',textAlign:'left'}}>
            <colgroup><col style={{width:48}}/><col style={{width:'28%'}}/><col style={{width:'19%'}}/><col style={{width:'12%'}}/><col style={{width:'15%'}}/><col style={{width:70}}/><col/></colgroup>
            <thead><tr><th scope="col" style={{...tableHeaderStyle,textAlign:'center',padding:'10px 4px'}}>Select</th><th scope="col" style={tableHeaderStyle}>Code</th><th scope="col" style={tableHeaderStyle}>Area (Package)</th><th scope="col" style={{...tableHeaderStyle,textAlign:'right'}}>Original Qty</th><th scope="col" style={{...tableHeaderStyle,textAlign:'right'}}>Planned Qty</th><th scope="col" style={tableHeaderStyle}>Unit</th><th scope="col" style={tableHeaderStyle}>Status</th></tr></thead>
            <tbody>
              {visible.map(p=>{const assigned=allocated.has(p.id);const eligible=available.some(a=>a.id===p.id);const checked=eligible&&ids.includes(p.id);return <tr key={p.id} style={{background:checked?'#e7f5f1':assigned?'#f3f6f8':'transparent',opacity:eligible?1:0.72}}>
                <td style={{...tableCellStyle,textAlign:'center',padding:'7px 4px'}}><input aria-label={`Select ${p.area_name}`} type="checkbox" checked={checked} disabled={busy||!eligible} onChange={e=>changeIds(e.target.checked?[...ids,p.id]:ids.filter(id=>id!==p.id))} style={{width:16,height:16,margin:0,accentColor:'#008b80',verticalAlign:'middle'}}/></td>
                <td style={{...tableCellStyle,overflowWrap:'anywhere'}}>{p.package_code}</td>
                <td style={{...tableCellStyle,overflowWrap:'anywhere',fontWeight:600}}>{p.area_name}</td>
                <td style={{...tableCellStyle,textAlign:'right',fontVariantNumeric:'tabular-nums'}}>{p.quantity??'—'}</td>
                <td style={{...tableCellStyle,textAlign:'right'}}>{checked?<input aria-label={`Quantity for ${p.area_name}`} type="number" min="0.000001" step="any" value={qty(p)} disabled={busy} onChange={e=>setQuantities(prev=>({...prev,[p.id]:e.target.value}))} required style={{width:'100%',minWidth:0,maxWidth:150,boxSizing:'border-box',height:34,minHeight:34,padding:'5px 8px',border:'1px solid #a9c9d4',borderRadius:6,background:'#fff',textAlign:'right',fontVariantNumeric:'tabular-nums'}}/>:<span style={{color:'#708394'}}>—</span>}</td>
                <td style={{...tableCellStyle,overflowWrap:'anywhere'}}>{unit(p)||'—'}</td>
                <td style={{...tableCellStyle,overflowWrap:'anywhere'}}><span style={{display:'inline-block',padding:'3px 8px',borderRadius:6,background:eligible?'#e4f3ee':'#e9eef2',color:eligible?'#176653':'#516477',fontSize:11,fontWeight:600}}>{assigned?'✓ Assigned':!eligible?(p.bd_bulk_ineligible_reason||'Unavailable'):checked?'Selected':'Available'}</span></td>
              </tr>})}
              {!visible.length&&<tr><td colSpan={7} style={{...tableCellStyle,textAlign:'center'}}>No matching original work packages.</td></tr>}
            </tbody>
          </table>
        </div>
        {!available.length&&<div className="operations-note" role="status">No eligible unallocated original packages remain in this cycle.</div>}
        <div className="operations-note" role="status" style={{display:'flex',justifyContent:'space-between',alignItems:'center',flexWrap:'wrap',gap:8}}><strong>{chosen.length} selected{selectedHidden?` (${selectedHidden} outside search)`:''}</strong><span><strong>Total selected quantity: </strong>{chosen.length?Array.from(totals).map(([u,q])=>`${q.toLocaleString('en-US',{maximumFractionDigits:6})} ${u||'(unit required)'}`).join(' + '):'0'}</span></div>
      </div>
      {single&&<div style={fieldGridStyle}><label className="operations-field"><span>Code *</span><input value={code} disabled={busy} onChange={e=>setSingleDetails(s=>({...s,package_code:e.target.value}))} required/></label><label className="operations-field"><span>Area *</span><input value={area} disabled={busy} onChange={e=>setSingleDetails(s=>({...s,area_name:e.target.value}))} required/></label><label className="operations-field"><span>Unit *</span><input value={unit(single)} disabled={busy} onChange={e=>setSingleDetails(s=>({...s,quantity_unit:e.target.value}))} required/></label>{reuse&&edited&&<label className="operations-field"><span>Correction reason *</span><input value={singleDetails.correction_reason} disabled={busy} onChange={e=>setSingleDetails(s=>({...s,correction_reason:e.target.value}))} required/></label>}</div>}
      <div style={{display:'grid',gap:10,minWidth:0,borderTop:'1px solid #dce7ed',paddingTop:12}}>
        <strong>Assignment Details</strong>
        <div style={fieldGridStyle}>
          <label className="operations-field"><span>Team Lead</span><input value={rw.team_leader_name??''} readOnly/></label>
          <label className="operations-field"><span>Target Date *</span><input type="date" value={date} disabled={busy} onChange={e=>setDate(e.target.value)} required/></label>
          {roles.map(role=><label className="operations-field" key={role}><span>{role.toUpperCase()} *</span><select value={assignees[role]} disabled={busy} onChange={e=>setAssignees(prev=>({...prev,[role]:e.target.value}))}><option value="">{reuse?'Carry original if still on team (or sole team member)':members[role].length===1?`Default: ${members[role][0].full_name}`:'Select employee'}</option>{members[role].map(m=><option key={m.user_id} value={m.user_id}>{m.employee_id?`${m.employee_id} · `:''}{m.full_name}</option>)}</select></label>)}
        </div>
        {!!chosen.length&&roles.some(role=>chosen.some(p=>resolveAssignee(p,role)==null))&&<div className="operations-note">Choose an eligible employee for each missing role. A common selection applies to every selected package.</div>}
        <label className="operations-field"><span>Rework Instructions *</span><textarea value={instructions} disabled={busy} onChange={e=>setInstructions(e.target.value)} required placeholder="What must be corrected in these files" style={{width:'100%',boxSizing:'border-box'}}/></label>
        {chosen.length>500&&<div className="operations-note">Select at most 500 packages in a single allocation.</div>}
        <div className="operations-actions" style={{display:'flex',justifyContent:'flex-end'}}><button className="operations-button" disabled={busy||!valid}>{busy?'Assigning…':`Assign ${chosen.length||''} ${chosen.length===1?'File':'Files'} & Notify`}</button></div>
      </div>
    </form></section>
}
