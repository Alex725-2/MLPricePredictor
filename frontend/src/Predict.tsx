import {useEffect,useRef,useState,type FormEvent} from 'react'
import {Link,useSearchParams} from 'react-router-dom'
import {ArrowRight,Plus,Trash2,Download,ChevronRight,ChevronLeft} from 'lucide-react'
import {api,useLoad,useReports,type Vehicle,type Result,type Entry,type Prediction,type Batch,type Feature} from './api'
import {Panel,Table,Chart,Notice,Warnings,Empty,fmt,val,usd,palette,names} from './ui'

const car=(v:Vehicle)=>[v.manufacturer,v.model,v.year].filter(Boolean).join(' · ')
const fields=['manufacturer','model','year','odometer']
function FormFields({features,vehicle,edit}:{features:Feature[];vehicle:Vehicle;edit:(v:Vehicle)=>void}){
 return <div className="fields">{features.map(f=>{
  const key=f.name
  const numeric=f.type!=='string'
  const title=names[key]??key
  return <label key={key}>{title}{f.required&&<span> *</span>}
    <input required={f.required} type={numeric?'number':'text'} step={f.type==='integer'?1:'any'}
     maxLength={f.max_length??undefined} min={f.bounds?.[0]} max={f.bounds?.[1]}
     pattern={!numeric&&f.required?'.*\\S.*':undefined} autoComplete="off"
     list={f.categories?key:undefined} value={vehicle[key]??''}
     placeholder={f.bounds?.join(' – ')??(f.default==='unknown'?'Неизвестно':f.default)??(key==='manufacturer'?'Выберите или введите':'Введите название')}
     onChange={e=>edit({...vehicle,[key]:e.target.value})}/>
  </label>
 })}</div>
}
function Details({result,versions}:{result:Result;versions?:Entry['model_versions']}){
 const primary=result.predictions.find(x=>x.is_primary)
 return <><div className="price"><span>{primary?.model_name} · основная модель</span><strong>{val(primary)}</strong>{primary&&!primary.is_valid&&<span>Исходный прогноз {usd(primary.raw_prediction_usd)}</span>}</div>
 <Warnings items={[...result.warnings,...result.predictions.flatMap(x=>x.warning?[x.warning]:[])]}/>
 <Table head={['Модель','Прогноз, USD',...(versions?['Версия']:[])]} rows={result.predictions.map(p=>[p.model_name,val(p),...(versions?[versions[p.model_id]]:[])])}/>
 <Chart label="Прогноз, USD" unit=" USD" horizontal height={219} data={result.predictions.filter(p=>p.is_valid).map(p=>({label:p.model_name,value:p.prediction_usd,color:palette[p.model_id]}))}/></>
}
export function csv(rows:Result[]){
 const cell=(x:unknown)=>{
  const raw=String(x??'')
  const s=typeof x==='string'&&/^[\s]*[=+@-]/.test(raw)?"'"+raw:raw
  return '"'+s.replaceAll('"','""')+'"'
 }
 const keys=Object.keys(rows[0].features)
 const ids=rows[0].predictions.map(p=>p.model_id)
 return '\uFEFF'+[[...keys,...ids.flatMap(id=>[id+'_usd',id+'_raw_usd',id+'_valid']),'warnings'],
 ...rows.map(r=>[...keys.map(k=>r.features[k]),...ids.flatMap(id=>{
  const p=r.predictions.find(x=>x.model_id===id)
  return [p?.prediction_usd,p?.raw_prediction_usd,p?.is_valid]
 }),r.warnings.join(' | ')])].map(r=>r.map(cell).join(';')).join('\r\n')
}
function download(rows:Result[]){
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([csv(rows)],{type:'text/csv;charset=utf-8'}))
 a.download='predictions.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
function Results({data}:{data:Prediction|Batch}){
 return <Panel title="Результат прогноза" action={'results' in data&&data.results.length>0&&<button onClick={()=>download(data.results)}><Download/> CSV</button>}>
 {'results' in data?<><Table head={['Автомобиль',...(data.results[0]?.predictions.map(p=>p.model_name)??[])]} rows={data.results.map(r=>[car(r.features),...r.predictions.map(p=>val(p))])}/>
 {data.results.map((r,i)=><Warnings key={i} items={[...r.warnings,...r.predictions.flatMap(p=>p.warning?[p.warning]:[])].map(w=>car(r.features)+' · '+w)}/>)}</>:<Details result={data}/>}
 <p>CatBoost v{data.model_version} · {fmt(data.prediction_ms,2)} мс · {data.currency}</p>
 <p className="mono">Идентификатор запроса · {data.request_id}</p>
 {data.limitations.map(l=><p key={l}>{l}</p>)}</Panel>
}
export function Predict({batch=false}:{batch?:boolean}){
 const q=useReports('features','examples')
 const [cars,setCars]=useState<Vehicle[]>([{}])
 const [result,setResult]=useState<Prediction|Batch>()
 const [error,setError]=useState('')
 const [busy,setBusy]=useState(false)
 const ctrl=useRef<AbortController|null>(null)
 const out=useRef<HTMLDivElement>(null)
 useEffect(()=>()=>ctrl.current?.abort(),[])
 useEffect(()=>{if(result||error)out.current?.scrollIntoView?.({block:'nearest'})},[result,error])
 if(!q.data)return <Notice {...q}/>
 const {features,examples}=q.data
 const ordered=[...fields,...features.map(f=>f.name).filter(k=>!fields.includes(k))].map(k=>features.find(f=>f.name===k)!)
 const change=(next:Vehicle[])=>{setCars(next);setResult(undefined);setError('')}
 const edit=(i:number,v:Vehicle)=>change(cars.map((x,j)=>i===j?v:x))
 async function submit(e:FormEvent){
  e.preventDefault()
  if(busy)return
  const c=ctrl.current=new AbortController()
  setBusy(true);setError('');setResult(undefined)
  const vehicles=cars.map(v=>Object.fromEntries(features.map(f=>{
   const value=v[f.name]
   return [f.name,f.type==='string'?String(value??'').trim()||f.default:Number(value)]
  })) as Vehicle)
  try {
   const r=batch?await api.batch(vehicles,c.signal):await api.predict(vehicles[0],c.signal)
   if(!c.signal.aborted)setResult(r)
  }catch(e){if(!c.signal.aborted)setError((e as Error).message)}
  finally{if(!c.signal.aborted)setBusy(false)}
 }
 return <><div className="line"><p>{batch?'До 100 автомобилей за один запрос.':'Укажите характеристики или выберите готовый пример.'} Поля со звёздочкой обязательны. <Link className="source-link" to="/guide?topic=features">Что означают признаки?</Link></p>
 {batch&&<button disabled={busy||!examples.rows.length} onClick={()=>change(examples.rows.map(r=>r.features))}>Загрузить все примеры</button>}</div>
 {features.filter(f=>f.categories).map(f=><datalist key={f.name} id={f.name}>{f.categories?.map(v=><option key={v} value={v}/>)}</datalist>)}
 <form onSubmit={submit}><fieldset disabled={busy}>
 {cars.map((v,i)=><Panel key={i} title={batch?'Автомобиль '+(i+1):'Характеристики автомобиля'} action={<div className="actions">
 <select aria-label={'Пример '+(i+1)} value="" onChange={e=>edit(i,examples.rows[Number(e.target.value)].features)}>
 <option disabled value="">Выбрать пример</option>{examples.rows.map((r,j)=><option key={j} value={j}>{r.unknown_model?'Неизвестная модель':car(r.features)}</option>)}</select>
 {batch&&<button type="button" aria-label={'Удалить автомобиль '+(i+1)} disabled={cars.length===1} onClick={()=>change(cars.filter((_,j)=>j!==i))}><Trash2/></button>}</div>}>
 <FormFields features={ordered.slice(0,4)} vehicle={v} edit={x=>edit(i,x)}/>
 <details open={!batch}><summary>Дополнительные признаки</summary><FormFields features={ordered.slice(4)} vehicle={v} edit={x=>edit(i,x)}/></details>
 </Panel>)}
 <div className="actions">{batch&&<button disabled={cars.length>=100} type="button" onClick={()=>change([...cars,{}])}><Plus/>Добавить автомобиль</button>}
 <button type="submit" className="primary">{busy?'Расчёт…':batch?'Рассчитать пакет ('+cars.length+')':'Рассчитать цену'}<ArrowRight/></button></div>
 </fieldset></form>
 <div ref={out}>{error&&<Notice error={error}/>}{result&&<Results data={result}/>}</div></>
}
function RecordDetails({id,close}:{id:string;close:()=>void}){
 const q=useLoad(id,s=>api.entry(id,s))
 if(!q.data)return <><button onClick={close}>Назад</button><Notice {...q}/></>
 const v=q.data
 return <Panel title={car(v.features)} action={<button onClick={close}>К истории</button>}><p>{new Date(v.created_utc).toLocaleString('ru-RU')} · {v.request_id}</p>
 <Details result={v} versions={v.model_versions}/>
 <div className="params">{Object.entries(v.features).map(([k,x])=><div key={k}>{names[k]}<b>{x}</b></div>)}</div></Panel>
}
export function HistoryPage(){
 const [search,setSearch]=useSearchParams()
 const page=Math.max(1,Number(search.get('page'))||1)
 const id=search.get('id')
 const q=useLoad(String(page),s=>api.page(page,s))
 const go=(n:number)=>setSearch({page:String(n)})
 if(id)return <RecordDetails id={id} close={()=>go(page)}/>
 if(!q.data)return <Notice {...q}/>
 const {items,total,page_size}=q.data
 return <><p>История хранится в памяти и теряется при перезапуске сервера. Время указано для вашего часового пояса.</p>
 <Panel title={'Записи · '+fmt(total)} action={<Link className="jump" to="/predict">Новый прогноз <ArrowRight/></Link>}>
 {!items.length?<Empty>Прогнозов пока нет</Empty>:<Table head={['Дата и время','Марка','Модель','Год','CatBoost','']} rows={items.map(v=>[new Date(v.created_utc).toLocaleString('ru-RU'),v.features.manufacturer,v.features.model,v.features.year,val(v.predictions.find(p=>p.is_primary)),<Link className="jump" to={'?page='+page+'&id='+v.id}>Подробнее <ChevronRight/></Link>])}/>}
 <div className="actions"><button aria-label="Назад" disabled={page<=1} onClick={()=>go(page-1)}><ChevronLeft/></button>{page} / {Math.max(1,Math.ceil(total/page_size))}<button aria-label="Далее" disabled={page*page_size>=total} onClick={()=>go(page+1)}><ChevronRight/></button></div>
 </Panel></>
}
