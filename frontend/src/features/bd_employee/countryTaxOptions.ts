const regions: Record<string, string> = {
  Europe: 'AL AD AT BY BE BA BG HR CY CZ DK EE FI FR DE GR HU IS IE IT XK LV LI LT LU MT MD MC ME NL MK NO PL PT RO RU SM RS SK SI ES SE CH TR UA GB VA',
  Asia: 'AF AM AZ BH BD BT BN KH CN GE HK IN ID IR IQ IL JP JO KZ KW KG LA LB MO MY MV MN MM NP KP OM PK PS PH QA SA SG KR LK SY TW TJ TH TL TM AE UZ VN YE',
  Africa: 'DZ AO BJ BW BF BI CV CM CF TD KM CG CD DJ EG GQ ER SZ ET GA GM GH GN GW CI KE LS LR LY MG MW ML MR MU MA MZ NA NE NG RW ST SN SC SL SO ZA SS SD TZ TG TN UG ZM ZW EH',
  'North America': 'AG BS BB BZ CA CR CU DM DO SV GD GT HT HN JM MX NI PA KN LC VC TT US',
  'South America': 'AR BO BR CL CO EC GY PY PE SR UY VE',
  Oceania: 'AU FJ KI MH FM NR NZ PW PG WS SB TO TV VU',
  Territories: 'AX AS AI AQ AW BM BQ BV IO KY CX CC CK CW FK FO GF PF TF GI GL GP GU GG HM IM JE MQ YT MS NC NU NF MP PN PR RE BL SH MF PM SX GS SJ TK TC UM VG VI WF'
}

const aliases: Record<string, string> = {
  US: 'USA America United States of America',
  GB: 'UK Britain Great Britain England Scotland Wales',
  AE: 'UAE Dubai Abu Dhabi Emirates',
  IN: 'IND Bharat',
  DE: 'Deutschland',
  KR: 'South Korea',
  NL: 'Holland',
  AU: 'AUS',
  CA: 'CAN',
  CH: 'Swiss Switzerland',
  NZ: 'NZ New Zealand'
}

const displayNames = new Intl.DisplayNames(['en'], {
  type: 'region'
})

export const countryOptions = Object.entries(regions)
  .flatMap(([region, codes]) =>
    codes.split(' ').map(code => ({
      code,
      name: displayNames.of(code) || code,
      region,
      search: `${code} ${displayNames.of(code)} ${region} ${aliases[code] || ''}`.toLowerCase()
    }))
  )
  .sort((a, b) => a.name.localeCompare(b.name))

type TaxOption = {
  label: string
  placeholder: string
  pattern?: string
}

const taxOptions: Record<string, TaxOption> = {
  IN: {
    label: 'GST Number',
    placeholder: 'Enter 15-character GSTIN',
    pattern: '[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]'
  },
  AE: {
    label: 'TRN',
    placeholder: 'Enter 15-digit TRN',
    pattern: '[0-9]{15}'
  },
  US: {
    label: 'EIN',
    placeholder: 'Enter EIN (XX-XXXXXXX)',
    pattern: '[0-9]{2}-?[0-9]{7}'
  },
  AU: {
    label: 'ABN',
    placeholder: 'Enter 11-digit ABN',
    pattern: '[0-9]{11}'
  },
  GB: {
    label: 'VAT Number',
    placeholder: 'Enter UK VAT registration number'
  },
  DE: {
    label: 'VAT ID',
    placeholder: 'Enter German VAT ID',
    pattern: '(DE)?[0-9]{9}'
  },
  FR: {
    label: 'VAT Number',
    placeholder: 'Enter French VAT number'
  },
  CA: {
    label: 'GST/HST Registration Number',
    placeholder: 'Enter GST/HST registration number'
  },
  SG: {
    label: 'GST Registration Number',
    placeholder: 'Enter GST registration number'
  },
  NZ: {
    label: 'GST Number',
    placeholder: 'Enter GST number'
  },
  SA: {
    label: 'VAT Number',
    placeholder: 'Enter VAT registration number'
  },
  JP: {
    label: 'Corporate Number',
    placeholder: 'Enter corporate number',
    pattern: '[0-9]{13}'
  },
  ZA: {
    label: 'VAT Number',
    placeholder: 'Enter VAT registration number'
  },
  BR: {
    label: 'CNPJ / CPF',
    placeholder: 'Enter tax registration number'
  },
  MX: {
    label: 'RFC',
    placeholder: 'Enter RFC number'
  },
  CN: {
    label: 'Tax Identification Number',
    placeholder: 'Enter tax identification number'
  },
  CH: {
    label: 'VAT Number / UID',
    placeholder: 'Enter Swiss VAT number or UID'
  }
}

const euCountries = new Set(
  'AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE'.split(' ')
)

export function getCountryTax(country: string): TaxOption {
  const code = countryOptions.find(c => c.name === country)?.code || ''

  if (taxOptions[code]) return taxOptions[code]

  if (euCountries.has(code)) {
    return {
      label: 'VAT Number',
      placeholder: 'Enter VAT registration number'
    }
  }

  return {
    label: 'Tax Identification Number',
    placeholder: 'Enter tax identification number'
  }
}