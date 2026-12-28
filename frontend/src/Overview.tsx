import {ArrowRight,ArrowUpRight,Database,Layers3,Boxes,GitBranch,BrainCircuit,CarFront,Workflow} from 'lucide-react'
import {Link} from 'react-router-dom'
import {PieChart,Pie,Cell,Tooltip,ResponsiveContainer} from 'recharts'
import {useReports,type Split} from './api'
import {Panel,Notice,fmt,usd,colors,palette,tip} from './ui'
import {CodeLink,ReadMore} from './Lessons'
import {github} from './api'
import {RagArchitecture} from './Rag'

declare const __SOURCE__:{count:number;min:string;max:string}
const date=(v:string)=>new Date(v).toLocaleDateString('ru-RU',{timeZone:'UTC'})
export function Source(){
 return <p>До очистки — {fmt(__SOURCE__.count)} объявлений за {date(__SOURCE__.min)} – {date(__SOURCE__.max)} (UTC). Этих полей в API нет, источник — data_quality_report.json.</p>
}
export function SplitChart({rows}:{rows:Record<Split,number>}){
 const data=Object.entries(rows).map(([k,value],i)=>({name:({train:'Обучение',validation:'Проверка',test:'Тест'} as Record<string,string>)[k],value,color:[colors[3],colors[2],colors[1]][i]}))
 const total=data.reduce((s,v)=>s+v.value,0)
 return <div className="split"><div className="ring"><ResponsiveContainer width="100%" height="100%"><PieChart>
 <Pie data={data} dataKey="value" startAngle={90} endAngle={-270} innerRadius="76%" outerRadius="97%" paddingAngle={3} cornerRadius={4} stroke="none" isAnimationActive={false}>
 {data.map(v=><Cell key={v.name} fill={v.color}/>)}</Pie><Tooltip {...tip} formatter={v=>fmt(Number(v))}/>
 </PieChart></ResponsiveContainer><div><b>{fmt(total)}</b><span>объявлений</span></div></div>
 <div className="split-list">{data.map(v=><div key={v.name}><span><i style={{background:v.color}}/>{v.name}</span><b>{fmt(v.value)}</b><span>{fmt(100*v.value/total,1)}%</span></div>)}</div></div>
}
export function Overview(){
 const q=useReports('models','metrics','features','training-history')
 if(!q.data)return <Notice {...q}/>
 const {models,metrics,features,'training-history':training}=q.data
 const stats=metrics.metrics[metrics.primary_model].test
 const primary=models.find(m=>m.is_primary)
 const total=Object.values(metrics.rows).reduce((a,b)=>a+b,0)
 const sorted=models.map(m=>({...m,mae:metrics.metrics[m.model_id].test?.mae_usd})).sort((a,b)=>(a.mae??Infinity)-(b.mae??Infinity))
 const max=Math.max(...sorted.map(m=>m.mae??0))
 return <>
 <section className="hero"><div className="hero-art"/><div className="hero-content">
 <div className="eyebrow"><span/> ML PRICE PREDICTOR</div>
 <h2>Прогноз стоимости авто</h2>
 <p>Оцените цену подержанного автомобиля в США<br/> и сравните прогнозы моделей машинного обучения.</p>
 <Link className="primary" to="/predict"><CarFront size={19}/> Рассчитать цену <ArrowRight size={18}/></Link>
 </div></section>
 <ReadMore topic="about">Как устроен проект</ReadMore>
 <div className="line"><h2>Метрики модели</h2><span className="model-label"><BrainCircuit size={17}/>{primary?.model_name}<span>·</span> Тест</span></div>
 <div className="cards">{([
  ['MAE',usd(stats?.mae_usd),'Средняя абсолютная ошибка',colors[3]],
  ['RMSE',usd(stats?.rmse_usd),'Среднеквадратичная ошибка',colors[2]],
  ['R²',fmt(stats?.r2,4),'Коэффициент детерминации',colors[1]],
  ['MAPE',stats?fmt(stats.mape_percent,2)+'%':'—','Средняя относительная ошибка','#f6ad64']
 ] as const).map(([title,value,desc,color],i)=><article key={title} style={{'--tone':color} as React.CSSProperties}><span><i/>{title}</span><strong>{value}</strong><small>{desc}</small>
 <svg className="mini" viewBox="0 0 42 36" aria-hidden>{[0,1,2,3].map((n)=>{
  const score=metrics.metrics[models[n]?.model_id]?.test
  const key=(['mae_usd','rmse_usd','r2','mape_percent'] as const)[i]
  const top=Math.max(...models.map(m=>Math.abs(metrics.metrics[m.model_id].test?.[key]??0)))
  if(!score||!top)return null
  const h=26*Math.abs(score[key])/top
  return <rect key={n} x={n*11} y={score[key]<0?30:30-h} width={7} height={h} rx={2} fill="currentColor" opacity={0.28+n*.23}><title>{models[n].model_name} · {fmt(score[key],i===2?4:2)}</title></rect>
 })}</svg></article>)}</div>
 <div className="grid overview">
 <Panel title="Сравнение моделей" action={<Link to="/models" className="jump">Подробнее <ArrowUpRight/></Link>}>
 <p className="subtitle">MAE на тесте, USD · меньше — лучше</p>
 <div className="bars">{sorted.map(m=><div key={m.model_id} title={m.model_name+' · '+usd(m.mae)}>
 <div className="line"><span>{m.model_name}{m.is_primary&&<em>Основная</em>}</span><b>{usd(m.mae)}</b></div>
 <div className="rail"><div style={{width:m.mae==null?'0':100*m.mae/max+'%',background:palette[m.model_id]}}/></div>
 </div>)}</div></Panel>
 <Panel title="Разделение данных" action={<Link className="jump" to="/dataset">Датасет <ArrowUpRight/></Link>}>
 <p className="subtitle">После очистки и группового разделения</p><SplitChart rows={metrics.rows}/></Panel>
 </div>
 <Panel title="Данные и обучение"><div className="facts">{([
 [Database,fmt(total),'После очистки'],[Layers3,features.length,'Признаков'],[Boxes,models.length,'Моделей, включая базовую'],[GitBranch,training.tree_count,'Деревьев CatBoost']
 ] as const).map(([Icon,value,label])=><div key={label}><Icon/><b>{value}</b>{label}</div>)}</div><Source/></Panel>
 </>
}

const flows=[
 ['Подготовка и обучение', ['CSV','Исходные объявления'],['Pandas · NumPy','Python читает и проверяет данные'],['Очистка','Очистка и нормализация'],['Групповое разделение','Связанные объявления остаются вместе'],['Обучение','Scikit-learn и CatBoost на обучающей выборке'],['Проверка','Выбор основной модели'],['Независимый тест','Независимая оценка'],['Файлы моделей','Joblib, CBM, JSON и SHA-256']],
 ['Прогноз в реальном времени',['React · TypeScript','Ввод признаков, Fetch API'],['ASP.NET Core Web API','C# и .NET 8, история и REST API'],['FastAPI · Pydantic','Валидация и нормализация'],['Сохранённые модели','Четыре прогноза в памяти'],['Ответ','JSON через .NET возвращается в браузер']]
] as const
export function Architecture(){
 return <><div className="line"><h2>От объявления до прогноза</h2><a className="jump" href={github}>GitHub <ArrowUpRight/></a></div>
 {flows.map(([title,...steps])=><Panel key={title} title={title} action={<Workflow/>}>
 <p>{title.startsWith('Подготовка')?'Стрелки показывают этапы подготовки данных, обучения и сохранения результатов.':'Стрелки показывают передачу данных при запросе. Сервисы используют контракты OpenAPI.'}</p>
 <div className="flow">{steps.map(([name,desc],i)=><div key={name}><small>0{i+1}</small><b>{name}</b><span>{desc}</span>{i<steps.length-1&&<ArrowRight/>}</div>)}</div>
 </Panel>)}<div className="grid"><Panel title="Путь HTTP-запроса">
 <p>React отправляет характеристики методом POST на /api/v1/predict. ASP.NET Core проверяет форму данных и запрашивает версии моделей. Типизированный HTTP-клиент передаёт запрос в FastAPI. Pydantic проверяет границы и нормализует значения, а сервис формирует таблицу для четырёх моделей.</p>
 <p>Python возвращает JSON с исходными оценками и предупреждениями. C# сохраняет результат каждого автомобиля в ограниченной истории процесса и возвращает ответ в браузер. После перезапуска история исчезает. Автоматического повтора POST нет, чтобы не создавать повторные записи.</p>
 <CodeLink file="backend/MLPricePredictor.Api/Controllers/PredictionsController.cs"/></Panel>
 <Panel title="Зачем два серверных приложения">
 <p>Python использует ту же реализацию преобразований и библиотек, что при обучении. C# отвечает за публичный контракт, обработку ошибок, отмену и историю. Интерфейс работает с одним адресом, а смена формата файла модели остаётся внутри Python.</p>
 <p>Цена разделения — дополнительный сетевой вызов, согласование схем и диагностика двух процессов. Если Python недоступен, сервер может отвечать на проверку доступности, но выдача прогноза будет невозможна.</p>
 <ReadMore topic="stack">Технологический стек</ReadMore></Panel></div>
 <Panel title="Данные для разных задач"><p>Сохранённые модели рассчитывают новые цены. JSON-отчёты содержат уже измеренные ошибки, важность и историю обучения. При переключении графика сервис отдаёт эти агрегаты без повторного запуска эксперимента.</p><ReadMore topic="serving">Как загружаются модели</ReadMore></Panel>
 <Panel title="MCP и AI Agent" action={<Workflow/>}>
 <div className="flow">{([
  ['React','MCP Explorer отправляет выбранный инструмент, AI Agent принимает вопрос'],
  ['ASP.NET Core','Проксирует запрос в Python-шлюз'],
  ['Шлюз и AI Agent','Для диалога агент обращается к Qwen3 4B Instruct через Ollama'],
  ['MCP Client','Открывает MCP-сессию и вызывает выбранные инструменты'],
  ['MCP Server','Запрашивает прогнозы, метрики и статистику у ML API, а поиск по базе знаний выполняет через RagService']
 ] as const).map(([name,desc],i)=><div key={name}><b>{name}</b><span>{desc}</span>{i<4&&<ArrowRight/>}</div>)}</div>
 <p>В режиме диалога MCP Client выполняет вызов, когда модель выбирает инструмент. Агент возвращает результат модели для следующего раунда. Простые вопросы могут завершиться ответом из Ollama без вызова инструмента. Поток NDJSON передаёт в React прогресс и итог, включая трассу вызовов MCP.</p>
 <ReadMore topic="mcp">Как работают MCP Explorer и AI Agent</ReadMore>
 </Panel>
 <Panel title="Контроль качества"><p>FastAPI проверяет SHA-256 перед загрузкой моделей. Автоматические тесты выполняются с помощью unittest, xUnit, Vitest и React Testing Library.</p></Panel>
 <Panel title="Запланировано"><p>PostgreSQL для постоянной истории · Docker для контейнеризации · CI/CD для автоматизации · VPS для размещения. Эти компоненты пока не запущены.</p></Panel>
 <RagArchitecture /></>
}
