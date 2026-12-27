import {lazy,Suspense,useEffect,useRef,useState} from 'react'
import {NavLink,Route,Routes,useLocation,Link} from 'react-router-dom'
import {LayoutDashboard,CarFront,Layers3,History,ChartNoAxesColumn,Database,SlidersHorizontal,ChartSpline,ChartScatter,Network,Menu,Sun,Moon,ArrowUpRight,PanelLeft,Code2,MessageCircle,Files,BookOpenCheck,Columns2,Search} from 'lucide-react'
import {request,github} from './api'
import {X,BookOpen,Activity} from 'lucide-react'
import {Guide} from './Guide'
import './guide.css'
import {Overview,Architecture} from './Overview'
import {Compare,Dataset,Importance,Training,Errors} from './Analysis'
import {Predict,HistoryPage} from './Predict'
import {Playground,RagAssistant,RagCompare,RagDiagnostics} from './Rag'
import {KnowledgeBase} from './Knowledge'
import {McpAgent,McpExplorer} from './Mcp'

const ProfilingPage=lazy(()=>import('./Profiling'))
function Profiling(){
 return <Suspense fallback={<p role="status">Загрузка страницы…</p>}><ProfilingPage/></Suspense>
}

const groups=[
 {name:'Рабочая область',links:[['/','Обзор',LayoutDashboard,Overview],['/predict','Прогноз цены',CarFront,Predict],['/batch','Пакетный прогноз',Layers3,()=> <Predict batch/>],['/history','История прогнозов',History,HistoryPage]]},
 {name:'Аналитика',links:[['/models','Сравнение моделей',ChartNoAxesColumn,Compare],['/dataset','Данные',Database,Dataset],['/importance','Важность признаков',SlidersHorizontal,Importance],['/training','Обучение',ChartSpline,Training],['/errors','Анализ ошибок',ChartScatter,Errors]]},
 {name:'LLM и RAG',links:[['/rag','RAG Assistant',BookOpenCheck,RagAssistant],['/llm','LLM Playground',MessageCircle,Playground],['/knowledge','Knowledge Base',Files,KnowledgeBase],['/rag-compare','LLM vs RAG',Columns2,RagCompare],['/rag-diagnostics','RAG Diagnostics',Search,RagDiagnostics]]},
 {name:'MCP',links:[['/mcp','MCP Explorer',Code2,McpExplorer],['/agent','AI Agent',MessageCircle,McpAgent]]},
 {name:'Проект',links:[['/guide','Как это работает',BookOpen,Guide],['/architecture','Архитектура',Network,Architecture],['/profiling','Профилирование и оптимизация',Activity,Profiling]]}
] as const
const pages=groups.flatMap(g=>[...g.links])
function Services(){
 const [status,set]=useState<(boolean|null)[]>([null,null])
 useEffect(()=>{
  let controller:AbortController
  const update=()=>{
   controller?.abort()
   const c=controller=new AbortController()
   Promise.all(['/health','/ready'].map((url,i)=>request<{status:string}>(url,c.signal).then(r=>r.status===(i?'ready':'ok')).catch(()=>false)))
    .then(s=>{if(!c.signal.aborted)set(s)})
  }
  update()
  const timer=setInterval(update,30000)
  return ()=>{clearInterval(timer);controller.abort()}
 },[])
 return <div className="services">{['Сервер','ML-сервис'].map((label,i)=>{
  const state=status[i]==null?'Проверка':status[i]?'Доступен':'Недоступен'
  return <span key={label} title={state} aria-label={label+' — '+state}><i className={status[i]==null?'':status[i]?'online':'offline'}/>{label}</span>
 })}</div>
}
export default function App(){
 const {pathname}=useLocation()
 const [light,setLight]=useState(()=>{
  try{return window.localStorage?.getItem('theme')==='light'}catch{return false}
 })
 const [open,toggle]=useState(false)
 const menu=useRef<HTMLButtonElement>(null)
 const close=useRef<HTMLButtonElement>(null)
 const [compact,collapse]=useState(false)
 const page=pages.find(p=>p[0]===pathname)
 useEffect(()=>{
  if(!open)return
  close.current?.focus()
  const wide=window.matchMedia('(min-width:1001px)')
  const reset=()=>toggle(false)
  wide.addEventListener('change',reset)
  return ()=>{
   wide.removeEventListener('change',reset)
   menu.current?.focus()
  }
 },[open])
 useEffect(()=>{
  document.documentElement.dataset.theme=light?'light':'dark'
  try{window.localStorage?.setItem('theme',light?'light':'dark')}catch{
   // При запрете хранилища тема действует до закрытия страницы.
  }
 },[light])
 useEffect(()=>{
  toggle(false);window.scrollTo(0,0)
  document.title=(page?.[1]??'Страница не найдена')+' · MLPricePredictor'
 },[page])
 return <div className={'shell '+(open?'open ':'')+(compact?'compact':'')} onKeyDown={e=>{if(e.key==='Escape')toggle(false)}}>
 {open&&<div className="veil" onClick={()=>toggle(false)}/>}
 <aside id="navigation">
 {open&&<button ref={close} className="close icon" aria-label="Закрыть меню" onClick={()=>toggle(false)}><X/></button>}
  <Link to="/" className="brand" aria-label="MLPricePredictor"><img src="/mark.svg" alt=""/><span>ML<span>Price</span>Predictor</span></Link>
  <nav>{groups.map(group=><div key={group.name}><small>{group.name}</small>{group.links.map(([path,label,Icon])=>
   <NavLink key={path} to={path} title={label} onClick={()=>toggle(false)}><Icon/><span>{label}</span></NavLink>)}</div>)}</nav>
  <a className="repo" href={github} target="_blank" rel="noreferrer"><Code2/><span>GitHub</span><ArrowUpRight/></a>
 </aside>
 <div className="workspace" inert={open}><header>
  <button ref={menu} className="icon mobile" aria-controls="navigation" aria-expanded={open} aria-label="Открыть меню" onClick={()=>toggle(true)}><Menu/></button>
  <button className="icon desktop" aria-label="Свернуть меню" onClick={()=>collapse(x=>!x)}><PanelLeft/></button>
  <h1>{page?.[1]}</h1><Services/>
  <button className="icon theme" aria-label={light?'Тёмная тема':'Светлая тема'} onClick={()=>setLight(!light)}>{light?<Moon/>:<Sun/>}</button>
 </header>
 <main key={pathname}><Routes>{pages.map(([path,, ,Page])=><Route key={path} path={path} element={<Page/>}/>)}<Route path="*" element={<Link to="/">Вернуться к обзору</Link>}/></Routes></main>
 </div></div>
}
