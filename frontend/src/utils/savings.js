export const SPEND_BANDS = [
  { value: 'under_5l', label: 'Under ₹5 L / month' },
  { value: '5l_25l', label: '₹5 L – ₹25 L / month' },
  { value: '25l_1cr', label: '₹25 L – ₹1 Cr / month' },
  { value: '1cr_5cr', label: '₹1 Cr – ₹5 Cr / month' },
  { value: 'over_5cr', label: 'Over ₹5 Cr / month' },
]

export const CLOUDS = [
  { value: 'aws', label: 'AWS' },
  { value: 'azure', label: 'Azure' },
  { value: 'gcp', label: 'Google Cloud' },
  { value: 'other', label: 'Other' },
]

export const spendBandLabel = (value) => SPEND_BANDS.find((b) => b.value === value)?.label ?? value

export const SAMPLE_BILL_URL = `${import.meta.env.BASE_URL}samples/focus-sample.csv`
