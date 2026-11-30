import { readFileSync } from 'node:fs'

export const DEFAULT_POLICY=Object.freeze(JSON.parse(readFileSync(new URL('../reference/operating-policy.json',import.meta.url),'utf8')))
const ranges={version:[1,1],basic_per_100ml:[1,100],fine_per_100ml:[1,100],pure_per_100ml:[1,100],
  basic_surplus_per_100ml:[1,100],basic_liquidity_buffer:[0,400],minimum_contribution:[1,200],processing_per_100ml:[1,30],estimated_strip_cost:[1,50],estimated_night_energy:[1,50],
  equipment_cap:[0,400],raw_daily_cap:[0,30],staple_offer_cap:[0,20]}
export function operatingPolicy(value){
  if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).length!==Object.keys(ranges).length||
    Object.entries(ranges).some(([k,[lo,hi]])=>!Object.hasOwn(value,k)||!Number.isInteger(value[k])||value[k]<lo||value[k]>hi)||
    value.basic_per_100ml>value.basic_surplus_per_100ml||value.basic_surplus_per_100ml>value.fine_per_100ml||value.fine_per_100ml>value.pure_per_100ml)throw new Error('invalid_operating_policy')
  return Object.fromEntries(Object.keys(ranges).map(k=>[k,value[k]]))
}
operatingPolicy(DEFAULT_POLICY)
