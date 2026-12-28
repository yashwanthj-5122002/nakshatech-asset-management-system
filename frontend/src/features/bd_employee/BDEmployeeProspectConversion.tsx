import { useEffect, useState, type FormEvent } from 'react'
import { Building2, CheckCircle2, FolderPlus, ShieldCheck, UserRoundCheck, X } from 'lucide-react'
import { apiFetch, apiFetchConfirmDuplicate, DuplicateDeniedError } from '../../lib/api'
import './bde-prospect-conversion.css'
import { countryOptions, getCountryTax } from './countryTaxOptions'

type Prospect = {
  id: number
  company_name: string
  contact_person: string | null
  contact_email: string | null
  contact_phone: string | null
  service_interest: string | null
}
type ClientOption = { id: number; client_code: string; client_name: string }
type DepartmentOption = { code: string; label: string }
type Options = { converted: boolean; converted_client_id: number | null; clients: ClientOption[]; departments: DepartmentOption[] }
type Converted = { client_id: number; client_code: string; client_name: string; already_converted: boolean }
type ClientForm = {
  client_code: string; client_name: string; contact_person_name: string
  contact_person_email: string; contact_person_phone: string; primary_phone: string
  client_email: string; organization_email: string; task: string; address: string; country: string
  gst_number: string; client_type: 'client' | 'uav'
}

export function BDEmployeeProspectConversion({
  prospect, onClose, onConverted, onViewClient, onCreateProject,
}: {
  prospect: Prospect
  onClose: () => void
  onConverted: () => void
  onViewClient: (clientId: number) => void
  onCreateProject: (clientId: number) => void
}) {
  const [options, setOptions] = useState<Options | null>(null)
  const [loading, setLoading] = useState(true)
  const [countrySearch, setCountrySearch] = useState('India')
  const [countryOpen, setCountryOpen] = useState(false)
  const [activeCountryIndex, setActiveCountryIndex] = useState(-1)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [converted, setConverted] = useState<Converted | null>(null)
  const [form, setForm] = useState<ClientForm>({
    client_code: '', client_name: prospect.company_name,
    contact_person_name: prospect.contact_person || '',
    contact_person_email: prospect.contact_email || '',
    contact_person_phone: prospect.contact_phone || '',
    primary_phone: prospect.contact_phone || '',
    client_email: prospect.contact_email || '', organization_email: '',
    task: prospect.service_interest || '', address: '', country: 'India',
    gst_number: '', client_type: 'client',
  })

  useEffect(() => {
    let cancelled = false
    void apiFetch<Options>(`/bd-employee/prospects/${prospect.id}/conversion-options`)
      .then(data => {
        if (cancelled) return
        setOptions(data)
        if (data.converted && data.converted_client_id) {
          const row = data.clients.find(c => c.id === data.converted_client_id)
          if (row) setConverted({client_id: row.id, client_code: row.client_code, client_name: row.client_name, already_converted: true})
        }
      })
      .catch(exc => { if (!cancelled) setError(exc instanceof Error ? exc.message : 'Could not load client options') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [prospect.id, prospect.company_name])

  const setField = <K extends keyof ClientForm>(key: K, value: ClientForm[K]) => setForm(old => ({...old, [key]: value}))
  const exactMatches = options?.clients.filter(c => c.client_name.trim().toLowerCase() === prospect.company_name.trim().toLowerCase()) || []

  const taxConfig = getCountryTax(form.country)

  const filteredCountries = countryOptions.filter(country =>
    country.search.includes(countrySearch.trim().toLowerCase())
  )

  useEffect(() => {
    if (!countryOpen || activeCountryIndex < 0) return

    document.getElementById(
      `bde-country-option-${activeCountryIndex}`
    )?.scrollIntoView({
      block: 'nearest',
      behavior: 'auto'
    })
  }, [countryOpen, activeCountryIndex])

  function selectCountry(country: string) {
    setActiveCountryIndex(-1)
    setForm(old => ({
      ...old,
      country,
      gst_number: old.country === country ? old.gst_number : ''
    }))
    setCountrySearch(country)
    setCountryOpen(false)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || loading || converted) return

    if (!countryOptions.some(c => c.name === form.country) ||
        countrySearch !== form.country) {
      setError('Please select a valid country from the dropdown.')
      return
    }
    setBusy(true); setError('')
    try {
      const data = await apiFetchConfirmDuplicate<Converted>(`/bd-employee/prospects/${prospect.id}/convert`, {
        method: 'POST',
        body: JSON.stringify({mode: 'new', client: {
            ...form, client_code: form.client_code.trim().toUpperCase(),
            client_name: prospect.company_name,
            contact_person_name: form.contact_person_name.trim(),
            primary_phone: form.primary_phone || null,
            client_email: form.client_email || null, organization_email: form.organization_email.trim() || null,
            contact_person_email: form.contact_person_email || null,
            contact_person_phone: form.contact_person_phone || null,
            task: form.task || null, address: form.address || null,
            gst_number: form.gst_number || null,
          }}),
      }, body => ({...body, client: {...(body.client as object), confirm_company_duplicate: true}}))
      setConverted(data)
      onConverted()
    } catch (exc) {
      if (exc instanceof DuplicateDeniedError) return
      setError(exc instanceof Error ? exc.message : 'Client conversion could not be completed')
    } finally { setBusy(false) }
  }

  return <div className="bde-modal-backdrop bde-convert-backdrop" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onClose() }}>
    <section className="bde-convert-dialog" role="dialog" aria-modal="true" aria-label="Convert prospect to client">
      <header className="bde-convert-header">
        <div><span className="bde-convert-eyebrow">BUSINESS DEVELOPMENT · CLIENT REGISTRATION</span>
          <h2>{converted ? (converted.already_converted ? 'Client Already Linked' : 'Client Created Successfully!') : 'Convert Prospect to Client'}</h2></div>
        <button type="button" className="bde-convert-icon" onClick={onClose} disabled={busy} aria-label="Close"><X size={20}/></button>
      </header>
      {converted ? <div className="bde-convert-success">
        <CheckCircle2 size={52} color="#13a66c"/>
        <h3>{converted.already_converted ? 'Client Already Linked' : 'Client Registered Successfully!'}</h3>
        <p><strong>{converted.client_name}</strong> is linked to this prospect.</p>
        <small>Client ID: {converted.client_code} · Your original contact history is preserved.</small>
        <div className="bde-convert-actions center">
          <button className="bde-convert-primary" type="button" onClick={() => onCreateProject(converted.client_id)}><FolderPlus size={17}/> Create Project for this Client</button>
          <button className="bde-convert-secondary" type="button" onClick={() => onViewClient(converted.client_id)}><Building2 size={17}/> View Client Details</button>
        </div>
      </div> : <>
        <div className="bde-convert-info"><UserRoundCheck size={18}/> Prospect details are prefilled below. Enter the official Client ID and review the details before saving.</div>
        {error && <div className="bde-convert-error" role="alert">{error}</div>}
        {loading ? <p className="bde-convert-muted">Checking your existing BD clients…</p> : options?.converted ?
          <p className="bde-convert-muted">This prospect has already been converted. Contact your BD Manager if its linked client is unavailable.</p> :
          <form onSubmit={submit} className="bde-convert-form">
            <div className="bde-convert-grid">
              <label>Company / Client Name *<input value={form.client_name} disabled readOnly title="Same company as prospect" /></label>
              <label>Client ID / Code *<input required maxLength={32} value={form.client_code} onChange={e => setField('client_code', e.target.value.toUpperCase())} placeholder="Enter unique official Client ID" /></label>
              <label>Contact Person *<input required minLength={2} maxLength={255} value={form.contact_person_name} onChange={e => setField('contact_person_name', e.target.value)}/></label>
              <label>Phone / WhatsApp<input maxLength={40} value={form.contact_person_phone} onChange={e => setField('contact_person_phone', e.target.value)}/></label>
              <label>Contact Person Email ID<input type="email" maxLength={255} value={form.contact_person_email} onChange={e => setField('contact_person_email', e.target.value)}/></label>
              <label>Client Email ID<input type="email" maxLength={255} value={form.client_email} onChange={e => setField('client_email', e.target.value)}/></label>
              <label>Organization Email ID<input type="email" maxLength={255} value={form.organization_email} onChange={e => setField('organization_email', e.target.value)}/></label>
              <label>Primary Service ({options?.departments?.length || 0} departments)
                <select value={form.task} onChange={e => setField('task', e.target.value)}>
                  <option value="">Select primary department</option>
                  {form.task && !(options?.departments || []).some(dept => dept.label === form.task) &&
                    <option value={form.task}>{form.task} (existing prospect service)</option>}
                  {(options?.departments || []).map(dept =>
                    <option key={dept.code} value={dept.label}>{dept.label}</option>)}
                </select>
              </label>

              <div style={{ position: 'relative', minWidth: 0 }}
  onBlur={e => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      setCountryOpen(false)
      setCountrySearch(form.country)
    }
  }}
  onKeyDown={e => {
    if (e.key === 'Escape') {
      setCountryOpen(false)
      setCountrySearch(form.country)
    }
  }}
>
  <label htmlFor="bde-country-search">Country *</label>
  <div style={{ position: 'relative', marginTop: 5 }}>
    <input
      id="bde-country-search"
      required
      autoComplete="off"
      value={countrySearch}
      placeholder="Search country..."
      aria-expanded={countryOpen}
      aria-controls="bde-country-options"
      style={{ width: '100%', paddingRight: 35 }}
      onFocus={() => {
        setCountrySearch('')
        setActiveCountryIndex(-1)
        setCountryOpen(true)
      }}
      onChange={e => {
        setCountrySearch(e.target.value)
        setActiveCountryIndex(-1)
        setCountryOpen(true)
      }}
      role="combobox"
      aria-autocomplete="list"
      aria-activedescendant={
        countryOpen && activeCountryIndex >= 0
          ? `bde-country-option-${activeCountryIndex}`
          : undefined
      }
      onKeyDown={e => {
        if (e.key === 'ArrowDown') {
          e.preventDefault()

          if (!countryOpen) {
            setCountrySearch('')
            setCountryOpen(true)
            setActiveCountryIndex(0)
            return
          }

          if (filteredCountries.length > 0) {
            setActiveCountryIndex(index =>
              Math.min(index + 1, filteredCountries.length - 1)
            )
          }
        }

        else if (e.key === 'ArrowUp') {
          e.preventDefault()

          if (!countryOpen) {
            setCountrySearch('')
            setCountryOpen(true)
            setActiveCountryIndex(0)
            return
          }

          if (filteredCountries.length > 0) {
            setActiveCountryIndex(index =>
              Math.max(index - 1, 0)
            )
          }
        }

        else if (e.key === 'Enter' && countryOpen) {
          e.preventDefault()

          const selected = filteredCountries[activeCountryIndex]

          if (selected) {
            selectCountry(selected.name)
          } else if (filteredCountries.length === 1) {
            selectCountry(filteredCountries[0].name)
          }
        }

        else if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          setCountryOpen(false)
          setCountrySearch(form.country)
          setActiveCountryIndex(-1)
        }

        else if (e.key === 'Tab') {
          setCountryOpen(false)
          setCountrySearch(form.country)
          setActiveCountryIndex(-1)
        }
      }}
    />
    <button
      type="button"
      aria-label="Show countries"
      tabIndex={-1}
      style={{
        position: 'absolute',
        right: 8,
        top: '50%',
        transform: 'translateY(-50%)',
        border: 0,
        background: 'transparent',
        cursor: 'pointer',
        color: '#17365d'
      }}
      onClick={() => {
        setCountrySearch(countryOpen ? form.country : '')
        setActiveCountryIndex(-1)
        setCountryOpen(!countryOpen)
      }}
    >
      &#9662;
    </button>
  </div>

  {countryOpen && (
    <div id="bde-country-options" role="listbox" style={{
      position: 'absolute',
      top: '100%',
      left: 0,
      right: 0,
      maxHeight: 230,
      overflowY: 'auto',
      background: '#ffffff',
      border: '1px solid #d5e0ec',
      borderRadius: 8,
      boxShadow: '0 8px 24px rgba(0,0,0,0.12)',
      zIndex: 100
    }}>
      {filteredCountries.length === 0 && (
        <div style={{ padding: 12, color: '#64748b' }}>
          No matching countries
        </div>
      )}

      {filteredCountries.map((country, index) => (
        <button
          key={country.code}
          id={`bde-country-option-${index}`}
          role="option"
          aria-selected={form.country === country.name}
          tabIndex={-1}
          type="button"
          onMouseEnter={() => setActiveCountryIndex(index)}
          onMouseDown={e => e.preventDefault()}
          onClick={() => selectCountry(country.name)}
          style={{
            display: 'block',
            width: '100%',
            textAlign: 'left',
            padding: '10px 12px',
            border: 0,
            borderBottom: '1px solid #f1f5f9',
            background: activeCountryIndex === index
              ? '#dbeafe'
              : form.country === country.name
                ? '#eaf3fc' : '#ffffff',
            color: '#17365d',
            cursor: 'pointer'
          }}
        >
          {country.name}
          <small style={{
            float: 'right',
            color: '#64748b'
          }}>
            {country.code}
          </small>
        </button>
      ))}
    </div>
  )}
</div>
              <label>
  {taxConfig.label} (optional)
  <input
    value={form.gst_number}
    maxLength={32}
    placeholder={taxConfig.placeholder}
    title={taxConfig.placeholder}
    onChange={e => setField(
      'gst_number',
      e.target.value.toUpperCase().replace(/\s/g, '')
    )}
  />
</label>
              <label className="bde-convert-wide">Address<textarea rows={2} maxLength={3000} value={form.address} onChange={e => setField('address', e.target.value)}/></label>
            </div>
            <div className="bde-convert-duplicate"><ShieldCheck size={18}/><div><strong>Duplicate Check</strong>
              <p>{exactMatches.length > 0 ? `${exactMatches.length} matching client(s) found in your register. You will be asked to Allow or Deny before a same-name client is created.` : 'No same-name client found in your accessible BD client register. The server checks all client names and IDs again before creation.'}</p>
            </div></div>
            <footer className="bde-convert-actions">
              <button type="button" className="bde-convert-secondary" onClick={onClose}>Cancel</button>
              <button type="submit" className="bde-convert-primary" disabled={busy}>
                {busy ? 'Saving…' : 'Create Client'}
              </button>
            </footer>
          </form>}
      </>}
    </section>
  </div>
}
