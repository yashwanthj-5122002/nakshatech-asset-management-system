import { AlertTriangle, Building2, CheckCircle2, FolderKanban, Plus, RefreshCcw, RefreshCw, ShieldCheck, X } from 'lucide-react'
import { type FormEvent, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ManagementClientPendingBadge, refreshManagementClientPending } from '../../../components/ManagementClientPendingBadge'
import { DashboardHeader } from '../../../components/DashboardHeader'
import { useAuth } from '../../../context/AuthContext'
import { apiFetch, apiFetchConfirmDuplicate } from '../../../lib/api'
import { operationalBucket } from '../components/register-utils'
import { BackToClientsButton, ClientDetailPanel, ClientProjectsPanel, ClientRegisterPanel, type RegisterClient } from '../components/ClientRegister'
import { useClientRegister } from '../components/useClientRegister'
import { uploadRevisionDocuments, type PendingDocument } from '../../commercial/commercial-api'
import { commercialFormProblems, commercialFormToPayload, emptyCommercialForm, type CommercialFormState } from '../../commercial/commercial-form'
import { CommercialDetailsSection } from '../../commercial/components/CommercialDetailsSection'
import { PendingDocumentsPicker } from '../../commercial/components/SupportingDocuments'
import type { CurrencyPayload } from '../../commercial/types'
import '../operations.css'
import { CountrySelect } from '../../management/CountrySelect'
type Client = {
  id:number; client_source?:'bd'|'management'; assigned_bd_name?:string|null; created_by_email?:string|null; client_code:string; client_name:string; client_email?:string|null; organization_email?:string|null;
  address?:string|null; location?:string|null; country?:string|null; gst_number?:string|null; contact_person_name:string;
  contact_person_email?:string|null; contact_person_phone?:string|null; bd_name?:string|null; source_person_name?:string|null;
  project_count:number; created_at:string; updated_at:string; created_by_name?:string|null; updated_by_name?:string|null; is_active:boolean
  /** Server-calculated creator permissions for the signed-in BD user. */
  can_edit?:boolean; can_delete?:boolean; can_edit_client_code?:boolean
}
type Project = {client_dashboard_financials?:{value_inr:number|null};project_source_team?:string; id:number;client_id:number;project_code:string;project_name:string;scope_text?:string|null;workflow_status:string; project_type?:string; pilot_payment_type?:string|null; tracking?:{stages:{delivery:{completed:number}};work_units:number}; feedback_status?:string|null; start_date?:string|null;end_date?:string|null}
type Dashboard = {clients:Client[];projects:Project[]}

type Pilot = { id:number;project_id:number;client_id:number;project_code:string;project_name:string;client_data_percentage:number;
  workflow_status:string;operational_completed_at:string|null;delivered_at:string|null;delivery_reference:string|null;
  satisfaction:string|null;feedback_note:string|null;paid_project_id:number|null;conversion_eligible:boolean;
  conversion_deferred:boolean;status:string }

type ClientForm = {client_code:string;client_name:string;client_email:string;organization_email:string;address:string;country:string;gst_number:string;contact_person_name:string;contact_person_email:string;contact_person_phone:string;bd_name:string}
type ProjectForm = {project_code:string;project_name:string;scope_text:string;start_date:string;end_date:string;description:string}

const emptyClient:ClientForm={client_code:'',client_name:'',client_email:'',organization_email:'',address:'',country:'India',gst_number:'',contact_person_name:'',contact_person_email:'',contact_person_phone:'',bd_name:''}
const emptyProject:ProjectForm={project_code:'',project_name:'',scope_text:'',start_date:'',end_date:'',description:''}

function automaticBdProjectPriority(startDate: string, endDate: string): string {
  if (!startDate || !endDate || endDate < startDate) return ''
  const start = Date.parse(`${startDate}T00:00:00Z`)
  const end = Date.parse(`${endDate}T00:00:00Z`)
  if (!Number.isFinite(start) || !Number.isFinite(end)) return ''
  const days = Math.round((end - start) / 86400000)
  return days <= 7 ? 'high' : days <= 14 ? 'medium' : 'low'
}
function taxLabelForCountry(country: string): string {
  const labels: Record<string, string> = {
    'india': 'GSTIN',
    'germany': 'VAT ID (USt-IdNr.)',
    'united kingdom': 'VAT Registration Number',
    'france': 'VAT Number',
    'italy': 'Partita IVA',
    'united states': 'Tax ID / EIN',
    'united states of america': 'Tax ID / EIN',
    'united arab emirates': 'VAT TRN',
    'uae': 'VAT TRN',
    'saudi arabia': 'VAT Registration Number',
    'australia': 'ABN',
    'canada': 'GST/HST Registration Number',
    'singapore': 'GST Registration Number',
    'indonesia': 'NPWP',
    'japan': 'Corporate Number / Invoice Registration Number'
  }

  return labels[country.trim().toLowerCase()] ?? 'Tax Registration Number'
}
export function BDClientManagementPage({ employeeMode = false, managementMode = false }: { employeeMode?: boolean; managementMode?: boolean } = {}) {
  const projectApi = employeeMode ? "/bd-employee/direct/projects" : "/operations/workflow/bd/projects"
  const clientApi = employeeMode ? "/bd-employee/direct/clients" : "/operations/workflow/bd/clients"
  const bdWorkspace = employeeMode ? "/bd-employee" : "/bd"
  const [projectType, setProjectType] = useState("regular")
  const { user } = useAuth()
  const managementViewer = user?.role === "management"
  const unified = !managementMode && (user?.role === "bd" || user?.role === "bd_employee")
  const autoBdName = (user?.role === "bd" || user?.role === "bd_employee") ? (user.full_name || "") : ""
  const showClientTabs = unified || managementViewer
  const [clientTab,setClientTab] = useState<"all"|"my"|"management">("all")
  const [data,setData]=useState<Dashboard|null>(null);const [selectedId,setSelectedId]=useState<number|null>(null)
  const selected=data?.clients.find(row=>row.id===selectedId)??null
  const managementSelected = managementMode || selected?.client_source === 'management'
  const freePilot = managementSelected && projectType === 'free_pilot'
  const isMine = (row:Client) => managementViewer ? row.client_source === 'bd' : row.client_source !== 'management' && (row.created_by_email ? row.created_by_email.toLowerCase() === user?.email.toLowerCase() : employeeMode && row.created_by_name === user?.full_name)
  const myCount = (data?.clients??[]).filter(isMine).length
  const managementCount = (data?.clients??[]).filter(row=>row.client_source==='management').length
  const visibleClients = useMemo(()=> (data?.clients??[]).filter(row=>!showClientTabs || clientTab==='all' || (clientTab==='management' ? row.client_source==='management' : isMine(row))),[data,showClientTabs,managementViewer,clientTab,user?.email,user?.full_name,employeeMode])
  const dashboardClientIds = new Set(visibleClients.map(row=>row.id))
  const dashboardProjects = [...new Map((data?.projects??[]).filter(row=>dashboardClientIds.has(row.client_id)).map(row=>[row.id,row])).values()]
  const financialTotal = (key:'value_inr') => {
    if (!data || dashboardProjects.some(row=>row.client_dashboard_financials?.[key] == null)) return 'Unavailable'
    return new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:2}).format(dashboardProjects.reduce((sum,row)=>sum+(row.client_dashboard_financials?.[key]??0),0))
  }
  const registerClients = useMemo(() => {
    if (!managementViewer) return visibleClients

    const projectsByClient = new Map<number, Map<number, typeof dashboardProjects[number]>>()

    for (const project of data?.projects ?? []) {
      if (!projectsByClient.has(project.client_id)) {
        projectsByClient.set(project.client_id, new Map())
      }
      projectsByClient.get(project.client_id)!.set(project.id, project)
    }

    return visibleClients.map(client => {
      const linked = [...(projectsByClient.get(client.id)?.values() ?? [])]
      const unavailable = linked.some(
        project => project.client_dashboard_financials?.value_inr == null
      )

      const total = linked.reduce(
        (sum, project) => sum + (project.client_dashboard_financials?.value_inr ?? 0),
        0
      )

      return {
        ...client,
        total_project_value_label: unavailable
          ? 'Unavailable'
          : new Intl.NumberFormat('en-IN', {
              style: 'currency',
              currency: 'INR',
              minimumFractionDigits: 2,
              maximumFractionDigits: 2
            }).format(total)
      }
    })
  }, [visibleClients, data, managementViewer])

  const register=useClientRegister(registerClients)
  const [showClientForm,setShowClientForm]=useState(false);const [showProjectForm,setShowProjectForm]=useState(false)
  const [clientForm,setClientForm]=useState<ClientForm>(emptyClient);const [projectForm,setProjectForm]=useState<ProjectForm>(emptyProject)
  // Edit reuses the Client Registration form; delete asks for an explicit confirmation.
  const [editingClient,setEditingClient]=useState<RegisterClient|null>(null);const [deletingClient,setDeletingClient]=useState<RegisterClient|null>(null)
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [notice,setNotice]=useState('')
  // Alerts are shown as a short-lived floating popup instead of an inline banner that shifts the page.
  const [alertVisible,setAlertVisible]=useState(false);const [alertSeq,setAlertSeq]=useState(0)
  function showError(message:string){setError(message);setAlertVisible(true);setAlertSeq(value=>value+1)}
  function clearError(){setError('');setAlertVisible(false)}
  const [commercial,setCommercial]=useState<CommercialFormState>(emptyCommercialForm);const [docs,setDocs]=useState<PendingDocument[]>([]);const [currencies,setCurrencies]=useState<CurrencyPayload|null>(null)
  const [delivery,setDelivery]=useState({priority:'medium',quantity:'',quantity_unit:'',performing_department_code:''})
  const automaticPriority = automaticBdProjectPriority(projectForm.start_date, projectForm.end_date)
  useEffect(()=>{void apiFetch<CurrencyPayload>('/commercial/currencies').then(setCurrencies).catch(()=>undefined)},[])
  function load(){
    clearError()
    const base = apiFetch<Dashboard>(managementMode ? '/management/client-register/assigned' : employeeMode ? '/bd-employee/direct/dashboard' : '/operations/workflow/bd/dashboard')
    if(managementViewer){
      void Promise.all([
        base,
        apiFetch<Omit<Client,'project_count'>[]>('/management/client-register')
      ]).then(([dashboard,intakes])=>{
        const codeKey = (code:string) => code.trim().toUpperCase()
        const clients:Client[] = dashboard.clients.map(row=>({
          ...row,
          client_source:'bd',
          can_edit:false,
          can_delete:false,
          can_edit_client_code:false
        }))
        for(const intake of intakes){
          const index = clients.findIndex(row=>codeKey(row.client_code)===codeKey(intake.client_code))
          if(index>=0){
            clients[index]={
              ...clients[index],
              client_source:'management',
              assigned_bd_name:intake.assigned_bd_name,
              can_edit:false,
              can_delete:false
            }
          }else{
            clients.push({
              ...intake,
              id:-intake.id,
              client_source:'management',
              project_count:0,
              created_by_name:intake.source_person_name,
              can_edit:false,
              can_delete:false,
              can_edit_client_code:false
            })
          }
        }
        setData({...dashboard,clients})
      }).catch(err=>showError(err instanceof Error?err.message:'Unable to load all clients'))
      return
    }
    void (unified ? Promise.all([base,apiFetch<Dashboard>('/management/client-register/assigned')]).then(([bd,management])=>{
      // Intake IDs and Finance client IDs belong to different tables. Negative IDs are UI-only.
      const clients:Client[] = [...bd.clients.map(row=>({...row,client_source:'bd' as const})),...management.clients.map(row=>({...row,id:-row.id,client_source:'management' as const}))]
      const bdIds = new Set(bd.clients.map(row=>row.id))
      const projects = [...bd.projects.filter(row=>row.project_source_team!=='management' && bdIds.has(row.client_id)),...management.projects.map(row=>({...row,client_id:-row.client_id}))]
      return {clients,projects}
    }) : base).then(setData).catch(err=>showError(err instanceof Error?err.message:'Unable to load clients'))
  }
  useEffect(load,[unified,managementViewer,employeeMode,managementMode,user?.id])


  const [pilots,setPilots]=useState<Pilot[]>([])
  const [showPilotForm,setShowPilotForm]=useState(false)
  const [pilotPercentage,setPilotPercentage]=useState('2')
  const [pilotDataRef,setPilotDataRef]=useState('Client-provided sample')
  const [conversionPilotId,setConversionPilotId]=useState<number|null>(null)
  const [pilotFeedback,setPilotFeedback]=useState<Record<number,{satisfaction:string;note:string}>>({})
  const [pilotDelivery,setPilotDelivery]=useState<Record<number,string>>({})
  function loadPilots(){if(managementMode)return;void apiFetch<Pilot[]>('/operations/pilots').then(setPilots).catch(()=>undefined)}
  useEffect(loadPilots,[])
  function openPilot(id:number){if(managementMode || id<0){openPaidProject(id);setProjectType("free_pilot");return}setSelectedId(id);setShowProjectForm(false);setConversionPilotId(null);setShowPilotForm(true);setProjectForm(emptyProject)}
  function openPaidProject(id:number,conversion:number|null=null){setProjectType('regular');setDocs([]);setSelectedId(id);setShowPilotForm(false);setConversionPilotId(conversion);setShowProjectForm(true);setProjectForm(emptyProject);setCommercial(emptyCommercialForm())}
  const conversionPrompt=conversionPilotId===null?pilots.find(p=>p.conversion_eligible&&!p.conversion_deferred)??null:null
  async function createPilot(){
    if(!selected)return
    if(!automaticPriority){showError('Select valid Start Date and End Date to calculate Priority.');return}
    if(!delivery.performing_department_code){showError('Select the performing department.');return}
    setBusy(true);clearError();setNotice('')
    try{
      const result=await apiFetch<Pilot>('/operations/pilots',{method:'POST',body:JSON.stringify({
        client_id:selected.id,project_code:projectForm.project_code,project_name:projectForm.project_name,
        start_date:projectForm.start_date,end_date:projectForm.end_date,scope_text:projectForm.scope_text,
        description:projectForm.description||null,quantity:delivery.quantity===''?null:Number(delivery.quantity),
        quantity_unit:delivery.quantity_unit||'unit',priority:automaticPriority,
        performing_department_code:delivery.performing_department_code,
        commercial_value:0,currency:'INR',po_wo_number:null,attachment_references:[],commercial:null,
        client_data_percentage:Number(pilotPercentage),client_data_reference:pilotDataRef.trim()
      })})
      setShowPilotForm(false);setProjectForm(emptyProject);setPilotDataRef('Client-provided sample');setPilotPercentage('2')
      setNotice(`${result.project_code} created as a non-billable pilot. Assign a Project Manager from BD Project Management.`)
      load();loadPilots()
    }catch(err){showError(err instanceof Error?err.message:'Unable to create pilot')}finally{setBusy(false)}
  }
  async function pilotAction(id:number,action:'deliver'|'feedback'|'defer',body?:unknown){
    setBusy(true);clearError()
    try{await apiFetch(`/operations/pilots/${id}/${action}`,{method:'POST',...(body!==undefined?{body:JSON.stringify(body)}:{})})
      setNotice(action==='deliver'?'Pilot delivery recorded. You can now record client feedback.':action==='feedback'?'Client feedback recorded.':'Conversion postponed; pilot remains available.')
      loadPilots()
    }catch(err){showError(err instanceof Error?err.message:'Pilot operation failed')}finally{setBusy(false)}
  }

  const [searchParams] = useSearchParams()
  // Creating a project: pre-select the department the client was registered for (no hard-coded default).
  useEffect(() => {
    if (!showProjectForm || !selected || delivery.performing_department_code) return
    const code = String((selected as {task?: string | null}).task || '').trim().toLowerCase().replace(/[\s-]+/g, '_')
    if (['ortho','lidar','mobile_mapping','laser_scanning','civil','survey','software'].includes(code)) setDelivery(d => ({...d, performing_department_code: code}))
  }, [showProjectForm, selected?.id, delivery.performing_department_code])
  useEffect(() => {
    const requested = Number(searchParams.get('client'))
    if (!managementViewer && Number.isInteger(requested) && requested > 0) { setSelectedId(requested); setShowProjectForm(searchParams.get('createProject') === '1') }
  }, [searchParams,managementViewer])

  useEffect(() => {
   if (!notice) return
   const handle = window.setTimeout(() => setNotice(''), 6000)
   return () => window.clearTimeout(handle)
  }, [notice])

  useEffect(() => {
   if (!error || !alertVisible) return
   const handle = window.setTimeout(() => setAlertVisible(false), 7000)
   return () => window.clearTimeout(handle)
  }, [error, alertSeq, alertVisible])
  const projects=(data?.projects??[]).filter(row=>row.client_id===selectedId).map(row=>({...row,status:operationalBucket(row.workflow_status)}))

  function openCreateClient(){
    setEditingClient(null);setClientForm({...emptyClient,bd_name:autoBdName});clearError();setShowClientForm(true)
  }
  function openEditClient(row:RegisterClient){
    // Backend flags are the only gate: Management rows and other BD users'
    // clients never open the form, whatever the UI state says.
    if(!row.can_edit||row.client_source==='management'||row.id<=0||busy)return
    setClientForm({
      client_code:row.client_code,client_name:row.client_name,client_email:row.client_email||'',
      organization_email:row.organization_email||'',address:row.address||'',country:row.country||'India',
      gst_number:row.gst_number||'',contact_person_name:row.contact_person_name,
      contact_person_email:row.contact_person_email||'',contact_person_phone:row.contact_person_phone||'',
      bd_name:row.bd_name||row.source_person_name||'',
    })
    setShowClientForm(false);clearError();setEditingClient(row)
  }
  function closeClientForm(){
    setShowClientForm(false);setEditingClient(null);setClientForm(emptyClient);clearError()
  }
  function clientPayload(){
    return {
      client_code:clientForm.client_code,client_name:clientForm.client_name,client_email:clientForm.client_email||null,
      organization_email:clientForm.organization_email||null,address:clientForm.address||null,gst_number:clientForm.gst_number||null,
      contact_person_name:clientForm.contact_person_name,contact_person_email:clientForm.contact_person_email||null,
      contact_person_phone:clientForm.contact_person_phone||null,bd_name:clientForm.bd_name||null,country:clientForm.country,source_team:'bd_team',is_active:true,
    }
  }
  async function submitClientForm(event:FormEvent){
    event.preventDefault();setBusy(true);clearError();setNotice('')
    const editing=editingClient
    try{
      const saved=editing?await apiFetch<Client>(`${clientApi}/${editing.id}`,{method:'PUT',body:JSON.stringify(clientPayload())}):await apiFetchConfirmDuplicate<Client>(clientApi,{method:'POST',body:JSON.stringify(clientPayload())})
      if(editing){
        // Creator id, registration date, source team and project ownership are
        // never part of this payload - the backend ignores them.
        setEditingClient(null);setClientForm(emptyClient)
        setNotice(`Client ID ${saved.client_code} updated.`)
      }else{
        setShowClientForm(false);setClientForm(emptyClient);setSelectedId(saved.id)
        setNotice(`Client ID ${saved.client_code} created.`)
      }
      load()
    }catch(err){showError(err instanceof Error?err.message:editing?'Unable to update client':'Unable to create client')}finally{setBusy(false)}
  }

  async function confirmDeleteClient(){
    const target=deletingClient
    if(!target||busy)return
    setBusy(true);clearError();setNotice('')
    try{
      await apiFetch(`${clientApi}/${target.id}`,{method:'DELETE'})
      setDeletingClient(null)
      if(editingClient?.id===target.id)closeClientForm()
      if(selectedId===target.id){setSelectedId(null);setShowProjectForm(false);setShowPilotForm(false)}
      setNotice(`Client ID ${target.client_code} deleted.`)
      load()
    }catch(err){
      // Nothing was removed: the client stays in the register as it was.
      setDeletingClient(null)
      showError(err instanceof Error?err.message:'Unable to delete client')
    }finally{setBusy(false)}
  }

  async function createProject(submit:boolean){
    if(!selected)return
    clearError();setNotice('')
    if(!automaticPriority){showError('Select valid Start Date and End Date to calculate Priority.');return}
    if(!delivery.performing_department_code){showError('Select the Performing Department before saving or submitting this project.');return}
    if (!managementSelected && projectType === 'paid_pilot' &&
        !(Number(commercial.estimated_amount) > 0)) {
      showError('Paid Pilot contract value must be greater than zero.')
      return
    }
    const problems=freePilot ? [] : commercialFormProblems(commercial)
    if(problems.length){showError(problems[0]);return}
    setBusy(true)
    try{
      // Project + Commercial Revision 1 are created in ONE request/transaction: either both exist or neither does.
      const result=await apiFetch<{project_id:number;project_code:string;commercial?:{baseline?:{id:number}|null}}>(managementSelected ? '/management/client-register/assigned/projects' : projectApi,{method:'POST',body:JSON.stringify({
        client_id:managementSelected ? Math.abs(selected.id) : selected.id,project_code:projectForm.project_code,project_name:projectForm.project_name,start_date:projectForm.start_date,end_date:projectForm.end_date,
        scope_text:projectForm.scope_text,quantity:delivery.quantity===''?null:Number(delivery.quantity),quantity_unit:delivery.quantity_unit||'unit',priority:automaticPriority,
        performing_department_code:delivery.performing_department_code,
        commercial_value:freePilot ? 0 : Number(commercial.estimated_amount),
        currency:freePilot ? "INR" : commercial.currency_code,
        po_wo_number:freePilot ? null : commercial.po_wo_reference.trim()||null,
        attachment_references:[],description:projectForm.description||null,
        commercial:freePilot ? null : commercialFormToPayload(commercial),
        project_type: projectType,
      })})
      if(managementSelected) refreshManagementClientPending()
      if(conversionPilotId!==null){
        try{
          await apiFetch(`/operations/pilots/${conversionPilotId}/link-paid`,{method:'POST',body:JSON.stringify({paid_project_id:result.project_id})})
          setConversionPilotId(null);loadPilots()
        }catch(linkErr){
          showError(`${result.project_code} was CREATED as a paid project, but its pilot link failed. Paid Project ID: ${result.project_id}. Reason: ${linkErr instanceof Error?linkErr.message:'Unknown error'}. Do not create a duplicate project.`)
          load();return
        }
      }
      const revisionId=result.commercial?.baseline?.id
      let failed:string[]=[]
      if(docs.length&&!freePilot&&!revisionId)failed=docs.map(doc=>doc.file.name)
      if(docs.length&&revisionId&&!freePilot)failed=await uploadRevisionDocuments(result.project_id,revisionId,docs)
      if(failed.length){
        setProjectForm(emptyProject);setCommercial(emptyCommercialForm());setDocs([]);setShowProjectForm(false);load()
        showError(`${result.project_code} was saved as a Draft with its commercial details, but ${failed.length} document(s) could not be uploaded (${failed.join(', ')}). Attach them from Project Management, then submit to Finance.`)
        return
      }
      setProjectForm(emptyProject);setCommercial(emptyCommercialForm());setDocs([]);setDelivery({priority:"medium",quantity:"",quantity_unit:"",performing_department_code:""});setShowProjectForm(false)
      if(submit){
        try { await apiFetch(projectApi + "/" + result.project_id + "/submit-finance",{method:"POST"}) }
        catch(err){ showError(result.project_code + " was saved as a draft. Retry submission in Project Management. " + (err instanceof Error ? err.message : ""));load();return }
      }
      setNotice(result.project_code + (submit ? " was submitted to Finance." : " was saved as a draft."));load()
    }catch(err){showError(err instanceof Error?err.message:'Unable to create project')}finally{setBusy(false)}
  }

  return <div className="operations-page">
    <DashboardHeader eyebrow="BUSINESS DEVELOPMENT · CLIENT INTELLIGENCE" title={managementMode ? "Management Clients" : "Client Management"} description={managementMode ? "Management clients assigned to you and their projects." : "Find an existing client before creating a new one — search the Client Register first. Project creation always starts from the selected Client ID."} details={<>
      <div><span>{showClientTabs ? "Total Clients" : "Clients on record"}</span><strong>{visibleClients.length}</strong></div>
      {showClientTabs && <><div><span>{managementViewer?'BD Clients':'My Clients'}</span><strong>{visibleClients.filter(isMine).length}</strong></div><div><span>Management Clients</span><strong>{visibleClients.filter(row=>row.client_source==='management').length}</strong></div></>}
      <div><span>Projects linked</span><strong>{dashboardProjects.length}</strong></div>
      {showClientTabs && <><div><span>Total Value</span><strong>{financialTotal('value_inr')}</strong></div></>}
    </>} actions={<><button className="operations-button secondary" onClick={load}><RefreshCcw size={16}/> Refresh</button>{!managementMode && !managementViewer && <button className="operations-button" onClick={openCreateClient}><Plus size={16}/> New Client</button>}</>} meta={<><span className="nk-meta-chip"><Building2 size={14}/> {visibleClients.length} clients on record</span><span className="nk-meta-chip"><FolderKanban size={14}/> Project creation starts from a selected Client ID</span><span className="nk-meta-chip"><ShieldCheck size={14}/> Client ID entered manually · duplicates rejected</span></>}/>
    {(notice||(error&&alertVisible))&&<div className="operations-toast-stack">
      {notice&&<div className="operations-toast success" role="status" aria-live="polite"><CheckCircle2 size={16}/><div>{notice}</div><button type="button" className="operations-toast-close" aria-label="Dismiss message" onClick={()=>setNotice('')}><X size={14}/></button></div>}
      {error&&alertVisible&&<div className="operations-toast error" role="alert" aria-live="assertive"><AlertTriangle size={16}/><div>{error}</div><button className="operations-button secondary" type="button" onClick={load}><RefreshCw size={14}/> Retry</button><button type="button" className="operations-toast-close" aria-label="Dismiss error" onClick={()=>setAlertVisible(false)}><X size={14}/></button></div>}
    </div>}

    {(showClientForm||editingClient)&&<section className="operations-panel"><header><div><span className="operations-kicker">{editingClient?'EDIT CLIENT':'NEW CLIENT'}</span><h2>{editingClient?'Edit Client':'Client Details'}</h2><p>{editingClient?'Update the client master details. Creator, registration date, source team and project history are never changed.':'Client ID is manually entered and duplicate IDs are rejected by the backend.'}</p></div></header><form className="operations-form-grid" onSubmit={submitClientForm}>
      <label className="operations-field"><span>Client Organization Name </span><input required value={clientForm.client_name} onChange={e=>setClientForm({...clientForm,client_name:e.target.value})}/></label>
      <label className="operations-field"><span>Client ID  (manual)</span><input required value={clientForm.client_code} disabled={Boolean(editingClient&&!editingClient.can_edit_client_code)} title={editingClient&&!editingClient.can_edit_client_code?'Client ID cannot be changed because this client has existing projects or linked records.':'Client ID is manually entered and duplicate IDs are rejected by the backend.'} onChange={e=>setClientForm({...clientForm,client_code:e.target.value.toUpperCase()})}/></label>
      <label className="operations-field"><span>Client Email ID</span><input type="email" value={clientForm.client_email} onChange={e=>setClientForm({...clientForm,client_email:e.target.value})}/></label>
      <label className="operations-field"><span>Organization Email ID</span><input type="email" value={clientForm.organization_email} onChange={e=>setClientForm({...clientForm,organization_email:e.target.value})}/></label>
     <div className="bd-country-align">
  <CountrySelect
    value={clientForm.country}
    onChange={(country) =>
      setClientForm(prev => ({ ...prev, country }))
    }
  />
</div>
      <label className="operations-field">
  <span>{taxLabelForCountry(clientForm.country)}</span>
  <input
    maxLength={32}
    value={clientForm.gst_number}
    onChange={e =>
      setClientForm(prev => ({
        ...prev,
        gst_number: e.target.value.toUpperCase()
      }))
    }
    placeholder={`Enter ${taxLabelForCountry(clientForm.country)}`}
  />
</label>
      <label className="operations-field"><span>Contact Person Name </span><input required value={clientForm.contact_person_name} onChange={e=>setClientForm({...clientForm,contact_person_name:e.target.value})}/></label>
      <label className="operations-field"><span>Contact Person Email ID</span><input type="email" value={clientForm.contact_person_email} onChange={e=>setClientForm({...clientForm,contact_person_email:e.target.value})}/></label>
      <label className="operations-field"><span>Contact Person Ph/no</span><input value={clientForm.contact_person_phone} onChange={e=>setClientForm({...clientForm,contact_person_phone:e.target.value})}/></label>
      <label className="operations-field"><span>BD Person Name</span><input value={clientForm.bd_name} disabled={Boolean(editingClient)} readOnly={Boolean(autoBdName)} title={editingClient?'BD Person is registration attribution and cannot be changed.':autoBdName?'BD Person is filled automatically from your login.':'BD Person is recorded with the registration.'} onChange={e=>setClientForm({...clientForm,bd_name:e.target.value})}/></label>
      <div className="operations-actions operations-span-2"><button className="operations-button" disabled={busy}>{busy?(editingClient?'Saving…':'Creating…'):(editingClient?'Save Changes':'Create Client')}</button><button type="button" className="operations-button secondary" disabled={busy} onClick={closeClientForm}>Cancel</button></div>
    </form></section>}

    {!selected && showClientTabs && <div className="unified-client-tabs" role="group" aria-label="Client source">
      {([['all','All Clients',data?.clients.length??0],['my',managementViewer?'BD Clients':'My Clients',myCount],['management','Management Clients',managementCount]] as const).map(([key,label,count])=><button key={key} type="button" className={'operations-button '+(clientTab===key?'':'secondary')} aria-pressed={clientTab===key} onClick={()=>{setClientTab(key);register.setPage(1)}}>{label} ({count}){key==='management'&&!managementViewer&&<ManagementClientPendingBadge/>}</button>)}
    </div>}
    {!selected&&<ClientRegisterPanel register={register} loading={!data&&!error} onView={setSelectedId} onCreateClient={managementMode || managementViewer ? undefined : openCreateClient} onCreateProject={managementViewer?undefined:id=>openPaidProject(id)} onCreatePilot={managementViewer?undefined:openPilot} onEdit={managementMode?undefined:openEditClient} onDelete={managementMode?undefined:(client=>setDeletingClient(client))}/>}

    {selected&&<>
      <BackToClientsButton onClick={()=>{setSelectedId(null);setShowProjectForm(false);setShowPilotForm(false)}}/>
      <ClientDetailPanel client={selected} onCreateProject={!managementViewer && selected.is_active ? ()=>openPaidProject(selected.id) : undefined} onCreatePilot={!managementViewer && selected.is_active ? ()=>openPilot(selected.id) : undefined} onEdit={managementMode?undefined:openEditClient} onDelete={managementMode?undefined:(client=>setDeletingClient(client))}/>


      {showPilotForm&&!managementSelected&&<section className="operations-panel"><header><div><span className="operations-kicker">FREE PILOT · {selected.client_code}</span><h2>Create Pilot Demonstration</h2><p>Client provides a small data sample, approximately 2%. The normal technical workflow runs in full. No Finance approval, client invoice, payment or expenses.</p></div></header>
        <form className="operations-form-grid" onSubmit={event=>{event.preventDefault();void createPilot()}}>
          <label className="operations-field"><span>Pilot Project ID *</span><input required value={projectForm.project_code} onChange={e=>setProjectForm({...projectForm,project_code:e.target.value.toUpperCase()})} placeholder="PILOT-001"/></label>
          <label className="operations-field"><span>Project Name *</span><input required value={projectForm.project_name} onChange={e=>setProjectForm({...projectForm,project_name:e.target.value})}/></label>
          <label className="operations-field"><span>Start Date *</span><input required type="date" value={projectForm.start_date} onChange={e=>setProjectForm({...projectForm,start_date:e.target.value})}/></label>
          <label className="operations-field"><span>End Date *</span><input required type="date" min={projectForm.start_date||undefined} value={projectForm.end_date} onChange={e=>setProjectForm({...projectForm,end_date:e.target.value})}/></label>
          <label className="operations-field operations-span-2"><span>Pilot Scope *</span><textarea required value={projectForm.scope_text} onChange={e=>setProjectForm({...projectForm,scope_text:e.target.value})}/></label>
          <label className="operations-field"><span>Client-provided data percentage *</span><input required type="number" min="0.01" max="100" step="0.01" value={pilotPercentage} onChange={e=>setPilotPercentage(e.target.value)}/></label>
          <label className="operations-field"><span>Client data reference *</span><input required minLength={3} value={pilotDataRef} onChange={e=>setPilotDataRef(e.target.value)}/></label>
          <label className="operations-field"><span>Performing Department *</span><select required value={delivery.performing_department_code} onChange={e=>setDelivery({...delivery,performing_department_code:e.target.value})}><option value="" disabled>Select Department</option><option value="ortho">ORTHO</option><option value="lidar">LiDAR</option><option value="mobile_mapping">Mobile Mapping</option><option value="laser_scanning">Laser Scanning</option><option value="civil">Civil</option><option value="survey">Survey</option><option value="software">Software</option></select></label>
          <label className="operations-field"><span>Priority</span><select className={`bd-auto-priority bd-auto-priority--${automaticPriority || 'unset'}`} value={automaticPriority} disabled><option value="">Select dates first</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
          <label className="operations-field"><span>Sample quantity (optional)</span><input type="number" min="0" step="0.001" value={delivery.quantity} onChange={e=>setDelivery({...delivery,quantity:e.target.value})}/></label>
          <label className="operations-field"><span>Quantity Unit</span><input value={delivery.quantity_unit} onChange={e=>setDelivery({...delivery,quantity_unit:e.target.value})}/></label>
          <div className="operations-note operations-span-2">Non-billable pilot: ₹0 client payment and no internal expense transactions. Finance and Software receive informational notifications. The standard PM assignment, processing and QA/QC follow the existing workflow.</div>
          <div className="operations-actions operations-span-2"><button className="operations-button" disabled={busy}>{busy?'Creating…':'Create Pilot'}</button><button type="button" className="operations-button secondary" disabled={busy} onClick={()=>setShowPilotForm(false)}>Cancel</button></div>
        </form>
      </section>}
      {pilots.filter(p=>p.client_id===selected.id).length>0&&<section className="operations-panel"><header><div><span className="operations-kicker">CLIENT PILOTS</span><h2>Sample Demonstrations</h2><p>Full operational completion is required before sample delivery; only positive feedback makes a pilot eligible for BD conversion.</p></div></header>
        {pilots.filter(p=>p.client_id===selected.id).map(p=><div key={p.id} className="operations-panel" style={{margin:'12px 0',padding:16}}>
          <strong>{p.project_code} — {p.project_name}</strong><div className="operations-note">Client sample: {p.client_data_percentage}% · Workflow: {p.workflow_status} · Pilot: {p.status} · Client feedback: {p.satisfaction||'Pending'} · Paid project: {p.paid_project_id??'None'}</div>
          {p.operational_completed_at&&!p.delivered_at&&<div className="operations-actions"><input aria-label="Delivery reference" placeholder="Client sample delivery link/reference" value={pilotDelivery[p.id]||''} onChange={e=>setPilotDelivery({...pilotDelivery,[p.id]:e.target.value})}/><button type="button" disabled={busy||!(pilotDelivery[p.id]||'').trim()} className="operations-button" onClick={()=>void pilotAction(p.id,'deliver',{delivery_reference:pilotDelivery[p.id]})}>Record Client Delivery</button></div>}
          {p.delivered_at&&!p.satisfaction&&<div className="operations-actions"><select aria-label="Client satisfaction" value={pilotFeedback[p.id]?.satisfaction||''} onChange={e=>setPilotFeedback({...pilotFeedback,[p.id]:{satisfaction:e.target.value,note:pilotFeedback[p.id]?.note||''}})}><option value="">Client feedback</option><option value="satisfied">Satisfied</option><option value="not_satisfied">Not Satisfied</option></select><input aria-label="Client feedback evidence" placeholder="Client feedback received (email/call/letter)" value={pilotFeedback[p.id]?.note||''} onChange={e=>setPilotFeedback({...pilotFeedback,[p.id]:{satisfaction:pilotFeedback[p.id]?.satisfaction||'',note:e.target.value}})}/><button type="button" className="operations-button" disabled={busy||!pilotFeedback[p.id]?.satisfaction||(pilotFeedback[p.id]?.note||'').trim().length<5} onClick={()=>void pilotAction(p.id,'feedback',pilotFeedback[p.id])}>Record Client Feedback</button></div>}
          {p.conversion_eligible&&<div className="operations-actions"><button type="button" className="operations-button" onClick={()=>openPaidProject(selected.id,p.id)}>Convert to Paid Project</button><button type="button" className="operations-button secondary" onClick={()=>void pilotAction(p.id,'defer')}>Not Now</button></div>}
        </div>)}
      </section>}

      {selected.is_active&&showProjectForm&&<section className="operations-panel"><header><div><span className="operations-kicker">{conversionPilotId?`PAID PROJECT FROM PILOT ${conversionPilotId}`:`NEW PROJECT · ${selected.client_code}`}</span><h2>{selected.client_name}</h2><p>One process: project information, delivery details, commercial &amp; billing details and supporting documents are submitted to Finance together. Client context is fixed for this Project.</p></div></header><form className="operations-form-grid" onSubmit={event=>{event.preventDefault();void createProject(false)}}>
        <div className="operations-span-2"><span className="operations-kicker">PROJECT INFORMATION</span></div>
        {conversionPilotId === null && <label className="operations-field">
          <span>Project Type</span>
          <select
            value={projectType}
            disabled={busy}
            onChange={e => {
              const nextType = e.target.value
              if (!managementSelected && nextType === 'free_pilot') {
                setProjectType('free_pilot')
                setShowProjectForm(false)
                setShowPilotForm(true)
                return
              }
              setProjectType(nextType)
            }}
          >
            <option value="regular">Regular</option>
            <option value="free_pilot">Free Pilot</option>
            <option value="paid_pilot">Paid Pilot</option>
          </select>
        </label>}
        <label className="operations-field"><span>Project ID * (manual)</span><input required value={projectForm.project_code} onChange={e=>setProjectForm({...projectForm,project_code:e.target.value.toUpperCase()})}/></label>
        <label className="operations-field"><span>Project Name / Short Title *</span><input required value={projectForm.project_name} onChange={e=>setProjectForm({...projectForm,project_name:e.target.value})}/></label>
        <label className="operations-field"><span>Start Date *</span><input required type="date" value={projectForm.start_date} onChange={e=>setProjectForm({...projectForm,start_date:e.target.value})}/></label>
        <label className="operations-field"><span>End Date *</span><input required type="date" min={projectForm.start_date||undefined} value={projectForm.end_date} onChange={e=>setProjectForm({...projectForm,end_date:e.target.value})}/></label>
        <label className="operations-field operations-span-2"><span>Project Scope *</span><textarea required value={projectForm.scope_text} onChange={e=>setProjectForm({...projectForm,scope_text:e.target.value})}/></label>

        <div className="operations-span-2"><span className="operations-kicker">DELIVERY / DEPARTMENT INFORMATION</span></div>
        <label className="operations-field"><span>Performing Department *</span><select required value={delivery.performing_department_code} onChange={e=>setDelivery({...delivery,performing_department_code:e.target.value})}>
          <option value="" disabled>Select Performing Department</option><option value="ortho">ORTHO</option><option value="lidar">LiDAR</option><option value="mobile_mapping">Mobile Mapping</option><option value="laser_scanning">Laser Scanning</option><option value="civil">Civil</option><option value="survey">Survey</option><option value="software">Software</option>
        </select></label>
        <label className="operations-field"><span>Priority</span><select className={`bd-auto-priority bd-auto-priority--${automaticPriority || 'unset'}`} value={automaticPriority} disabled><option value="">Select dates first</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
        <label className="operations-field"><span>Planned quantity (optional)</span><input type="number" min="0" step="0.001" value={delivery.quantity} onChange={e=>setDelivery({...delivery,quantity:e.target.value})}/></label>
        <label className="operations-field"><span>Quantity unit</span><input value={delivery.quantity_unit} onChange={e=>setDelivery({...delivery,quantity_unit:e.target.value})} placeholder="e.g. sq.km, sites"/></label>
        <div className="operations-note operations-span-2">{managementSelected ? "Finance reviews the project and assigns the Project Manager." : "After submission, assign the Project Manager for the selected Performing Department."}</div>

        {!freePilot && <><div className="operations-span-2"><CommercialDetailsSection form={commercial} onChange={setCommercial} currencies={currencies} disabled={busy}/></div>

        <div className="operations-span-2"><span className="operations-kicker">SUPPORTING DOCUMENTS</span></div>
        <div className="operations-span-2"><PendingDocumentsPicker docs={docs} onChange={setDocs} disabled={busy}/></div></>}
        {freePilot && <div className="operations-note operations-span-2">Free Pilot. Finance closes it after client feedback.</div>}

        <div className="operations-span-2"><span className="operations-kicker">ASSIGN TO MANAGER</span></div>
        <div className="operations-actions operations-span-2"><button className="operations-button secondary" disabled={busy}>{busy?'Saving…':'Save Draft'}</button><button type="button" className="operations-button" disabled={busy} onClick={()=>void createProject(true)}>{busy?'Assigning…':'Assign to Manager'}</button><button type="button" className="operations-button secondary" onClick={()=>setShowProjectForm(false)}>Cancel</button></div>
      </form></section>}

      <ClientProjectsPanel clientCode={selected.client_code} projects={projects} showFinancials={managementViewer}/>
      {managementSelected && projects.length > 0 && <section className="operations-panel"><h3>Progress and feedback</h3>{projects.map(row => <div className="operations-actions" key={row.id}>
        <Link to={bdWorkspace + "/projects?project=" + row.id}>{row.project_code}</Link>
        <span>{row.project_type === "pilot" ? (row.pilot_payment_type === "free" ? "Free Pilot" : "Paid Pilot") : "Regular"}</span>
        <span>{row.tracking?.stages.delivery.completed ?? 0} / {row.tracking?.work_units ?? 0} work units delivered</span>
        <Link to={bdWorkspace + "/feedback?project=" + row.id}>{row.feedback_status ? "Feedback: " + row.feedback_status.replaceAll("_"," ") : "View feedback and lifecycle"}</Link>
      </div>)}</section>}
    </>}

    {deletingClient&&<div role="dialog" aria-modal="true" aria-labelledby="delete-client-title" aria-describedby="delete-client-message" style={{position:'fixed',inset:0,zIndex:9999,background:'rgba(5,18,32,0.65)',display:'flex',alignItems:'center',justifyContent:'center',padding:16}}>
      <div className="operations-panel" style={{width:'min(460px,100%)',padding:24}}>
        <span className="operations-kicker">CLIENT REGISTER</span>
        <h2 id="delete-client-title">Delete Client</h2>
        <p id="delete-client-message">Are you sure you want to delete this client? This action cannot be undone.</p>
        <p className="operations-note">{deletingClient.client_code} · {deletingClient.client_name}</p>
        <div className="operations-actions">
          <button type="button" className="operations-button secondary" disabled={busy} onClick={()=>setDeletingClient(null)}>Cancel</button>
          <button type="button" className="operations-button client-delete-confirm" disabled={busy} onClick={()=>void confirmDeleteClient()}>{busy?'Deleting…':'Delete Client'}</button>
        </div>
      </div>
    </div>}

    {conversionPrompt&&<div role="dialog" aria-modal="true" aria-label="Pilot conversion decision" style={{position:'fixed',inset:0,zIndex:9999,background:'rgba(5,18,32,0.65)',display:'flex',alignItems:'center',justifyContent:'center',padding:16}}>
      <div className="operations-panel" style={{width:'min(540px,100%)',maxHeight:'85vh',overflowY:'auto',padding:24}}>
        <span className="operations-kicker">BD ACTION REQUIRED · CLIENT SATISFIED</span><h2>Convert Pilot to Paid Project?</h2>
        <p>{conversionPrompt.project_code} completed its operational workflow, was delivered to the client, and received positive client feedback.</p>
        <p>Only BD can decide. Conversion opens the normal paid-project form; no paid project is created until you submit its commercial details.</p>
        <div className="operations-actions"><button className="operations-button" onClick={()=>openPaidProject(conversionPrompt.client_id,conversionPrompt.id)}>Convert to Paid Project</button><button className="operations-button secondary" onClick={()=>void pilotAction(conversionPrompt.id,'defer')}>Not Now</button></div>
      </div>
    </div>}
  </div>
}