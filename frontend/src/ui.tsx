import type {ReactNode} from 'react'
import {AlertTriangle,LoaderCircle,Inbox} from 'lucide-react'
import {ResponsiveContainer,BarChart,Bar,XAxis,YAxis,Tooltip,CartesianGrid,Cell,Legend,LineChart,Line} from 'recharts'
import type {Estimate} from './api'

export const colors=['#8193af','#a18afa','#539bff','#28d2bd']
export const palette:Record<string,string>={catboost:colors[3],random_forest:colors[2],linear_regression:colors[1],dummy_regressor:colors[0]}
export const names:Record<string,string>={manufacturer:'Марка',model:'Модель',year:'Год выпуска',odometer:'Пробег, мили',condition:'Состояние',cylinders:'Цилиндры',fuel:'Топливо',transmission:'Коробка передач',drive:'Привод',type:'Кузов',paint_color:'Цвет',title_status:'Статус документов',state:'Штат'}
export const fmt=(n?:number|null,digits=0)=>n==null?'—':n.toLocaleString('ru-RU',{maximumFractionDigits:digits,minimumFractionDigits:digits})
export const usd=(n?:number|null,digits=2)=>n==null?'—':'$'+fmt(n,digits)
export const val=(v?:Estimate)=>v?.is_valid && v.prediction_usd!=null?usd(v.prediction_usd):'Нет оценки'
export const axis={tick:{fill:'var(--muted)',fontSize:12},axisLine:false,tickLine:false}
export const tip={contentStyle:{background:'var(--panel)',border:'1px solid var(--border)',borderRadius:10,color:'var(--text)'},itemStyle:{color:'var(--text)'},cursor:{fill:'var(--hover)'}}
export function Notice({error,retry}:{error?:string;retry?:()=>void}){
 return error?<div className="notice" role="alert"><AlertTriangle/>{error}{retry&&<button onClick={retry}>Повторить</button>}</div>:<div role="status" className="empty"><LoaderCircle className="spin"/>Загрузка данных…</div>
}
export function Empty({children='Нет данных'}:{children?:ReactNode}){return <div className="empty"><Inbox/>{children}</div>}
export function Panel({title,action,children}:{title:string;action?:ReactNode;children:ReactNode}){
 return <section className="panel"><div className="line"><h2>{title}</h2>{action}</div>{children}</section>
}
export function Tabs<T extends string>({items,value,onChange}:{items:Record<T,string>;value:T;onChange:(key:T)=>void}){
 return <div className="tabs">{(Object.keys(items) as T[]).map(k=><button key={k} aria-pressed={k===value} onClick={()=>onChange(k)}>{items[k]}</button>)}</div>
}
export function Table({head,rows}:{head:string[];rows:ReactNode[][]}){
 return rows.length?<div className="scroll"><table><thead><tr>{head.map((h,i)=><th key={i}>{h}</th>)}</tr></thead><tbody>{rows.map((row,i)=><tr key={i}>{row.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table></div>:<Empty/>
}
type Datum={label:string;value:number|null;color?:string}
export function Chart({data,label,horizontal=false,height=255,line=false,unit=''}:{data:Datum[];label:string;horizontal?:boolean;height?:number;line?:boolean;unit?:string}){
 if(!data.some(v=>v.value!=null))return <Empty/>
 const elements=<>
  <CartesianGrid stroke="var(--border)" strokeDasharray="3 5" horizontal={!horizontal} vertical={horizontal}/>
  <XAxis {...axis} type={horizontal?'number':'category'} dataKey={horizontal?undefined:'label'} tickFormatter={v=>horizontal?fmt(v):String(v)} minTickGap={14}/>
  <YAxis {...axis} type={horizontal?'category':'number'} dataKey={horizontal?'label':undefined} width={horizontal?115:62} interval={horizontal?0:'preserveEnd'} tickFormatter={v=>horizontal?String(v):fmt(v)}/>
  <Tooltip {...tip} formatter={v=>fmt(Number(v),Number.isInteger(Number(v))?0:2)+unit}/>
  <Legend iconType="circle" iconSize={8}/>
 </>
 return <div className="chart" style={{height}} aria-label={label}><ResponsiveContainer width="100%" height="100%">
 {line?<LineChart data={data}>{elements}<Line dataKey="value" name={label} dot={false} stroke={colors[3]} strokeWidth={3} isAnimationActive={false}/></LineChart>:
 <BarChart data={data} layout={horizontal?'vertical':'horizontal'}>{elements}<Bar name={label} dataKey="value" maxBarSize={38} radius={horizontal?[0,5,5,0]:[5,5,0,0]} fill={colors[3]} isAnimationActive={false}>{data.map((v,i)=><Cell key={i} fill={v.color||colors[3]}/>)}</Bar></BarChart>}
 </ResponsiveContainer></div>
}
export function Warnings({items}:{items:string[]}){return <>{[...new Set(items)].map(x=><div className="notice" key={x}><AlertTriangle size={17}/>{x}</div>)}</>}
