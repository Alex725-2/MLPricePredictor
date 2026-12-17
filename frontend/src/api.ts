import {useEffect,useState} from 'react'

export const github='https://github.com/Alex725-2/MLPricePredictor'

export type Vehicle = Record<string,string|number>
export type Feature = {name:string;type:string;required:boolean;bounds:[number,number]|null;categories:string[]|null;max_length:number|null;default:string|null;unit:string|null}
export type Model = {model_id:string;model_name:string;is_primary:boolean;version:string;bytes:number;load_seconds:number}
export type Estimate = Pick<Model,'model_id'|'model_name'|'is_primary'> & {
  raw_prediction_usd:number;prediction_usd:number|null;is_valid:boolean;warning:string|null}
export type Result = {features:Vehicle;predictions:Estimate[];warnings:string[]}
type Meta = {request_id:string;api_version:string;primary_model:string;model_version:string;prediction_ms:number;limitations:string[];currency:string}
export type Prediction = Result & Meta
export type Batch = Meta & {results:Result[]}
export type Entry = Result & {id:string;request_id:string;created_utc:string;model_versions:Record<string,string>}
export type Page = {items:Entry[];total:number;page:number;page_size:number}
export type Split = 'train'|'validation'|'test'
export type Scores = {mae_usd:number;rmse_usd:number;r2:number;mape_percent:number;median_absolute_error_usd:number;negative_count:number;negative_percent:number;min_usd:number;max_usd:number;mean_signed_error_usd:number|null}
type Metrics = {primary_model:string;rows:Record<Split,number>;metrics:Record<string,Record<Split,Scores|null>>}
export type Bucket = {label:string;count:number;median_price:number|null}
type Dataset = Record<'price_usd'|'odometer_miles'|'year'|'top_20_manufacturers'|'manufacturers',Bucket[]> & {unknown:Record<string,number>;total_rows:number}
type Histogram = {histogram_counts:number[];upper_bounds_inclusive:number[];cumulative_percent:number[]}
type Errors = {distribution:{absolute_usd:Histogram;relative_percent:Histogram;absolute_percentiles_usd:Record<string,number>};
  groups:{price:Record<string,{count:number;metrics:Pick<Scores,'mae_usd'|'rmse_usd'|'mape_percent'|'mean_signed_error_usd'>|null}>}}
type Analytics = {dataset:Dataset;test_errors:Record<string,Errors>;test_actual_vs_predicted:Record<string,number>[]}
type Training = {history:Record<'learn'|'validation',Record<'MAE'|'RMSE',number[]>>;best_iteration:number;tree_count:number;
  params:Record<string,string|boolean|number>;fit_seconds:number;fit_params:{early_stopping_rounds:number};stop_reason:string;iterations_run:number}
type Reports = {
  models:Model[];features:Feature[];metrics:Metrics;analytics:Analytics
  examples:{rows:{features:Vehicle;unknown_model:boolean}[]}
  'feature-importance':{catboost:{method:string;ranking:{feature:string;percent:number}[]};random_forest:{original:Record<string,number>;method:string};explanation:string}
  'training-history':Training
}
const base='/api/v1/'
const messages:Record<number,string>={422:'Проверьте характеристики автомобиля',502:'Ошибка ответа ML-сервиса',503:'Сервис временно недоступен',504:'Время ожидания истекло'}
export async function request<T>(url:string,signal:AbortSignal,body?:unknown):Promise<T>{
  let response:Response
  try {
    response=await fetch(url,{signal,...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})})
  } catch(error) {
    if(signal.aborted) throw error
    throw new Error('Нет соединения с API. Проверьте запуск сервисов.')
  }
  if(!response.ok){
    const problem=await response.json().catch(()=>null)
    const fields=Object.keys(problem?.errors??{})
    throw new Error([String(response.status),messages[response.status]??problem?.title??'Ошибка API',problem?.detail,fields.join(', '),problem?.correlation_id].filter(Boolean).join(' · '))
  }
  return response.json() as Promise<T>
}
export const api={
  predict:(vehicle:Vehicle,s:AbortSignal)=>request<Prediction>(base+'predict',s,vehicle),
  batch:(vehicles:Vehicle[],s:AbortSignal)=>request<Batch>(base+'predict/batch',s,{vehicles}),
  page:(page:number,s:AbortSignal)=>request<Page>(base+'history?page='+page+'&page_size=10',s),
  entry:(id:string,s:AbortSignal)=>request<Entry>(base+'history/'+encodeURIComponent(id),s)
}
export function useLoad<T>(key:string,load:(signal:AbortSignal)=>Promise<T>){
  const [state,set]=useState<{key:string;data?:T;error?:string}>()
  const [attempt,retry]=useState(0)
  useEffect(()=>{
    const c=new AbortController()
    set({key})
    load(c.signal).then(data=>{if(!c.signal.aborted)set({key,data})})
      .catch(e=>{if(!c.signal.aborted)set({key,error:e.message})})
    return ()=>c.abort()
  },[key,attempt])
  return {...(state?.key===key?state:{}),retry:()=>retry(n=>n+1)}
}
export function useReports<K extends keyof Reports>(...keys:K[]){
  return useLoad(keys.join(','),async s=>{
    const values=await Promise.all(keys.map(async k=>[k,await request<Reports[K]>(base+k,s)]))
    return Object.fromEntries(values) as Pick<Reports,K>
  })
}
