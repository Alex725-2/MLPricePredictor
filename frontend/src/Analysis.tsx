import {ReadMore} from './Lessons'
import {useState} from 'react'
import {CartesianGrid,Legend,Line,LineChart,ReferenceLine,ResponsiveContainer,Scatter,ScatterChart,Tooltip,XAxis,YAxis,Brush} from 'recharts'
import {useReports,type Split,type Bucket,type Model} from './api'
import {SplitChart,Source} from './Overview'
import {Chart,Panel,Table,Tabs,Notice,fmt,usd,colors,names,palette,axis,tip,Empty} from './ui'

const principles:Record<string,string>={
 dummy_regressor:'Медиана цен обучающей выборки для любого автомобиля. Ориентир для сравнения.',
 linear_regression:'Линейная комбинация числовых и закодированных категориальных признаков.',
 random_forest:'Усреднение прогнозов деревьев, построенных на разных подвыборках.',
 catboost:'Градиентный бустинг с обработкой категорий. Каждое дерево уточняет прогноз ансамбля.'
}
export function Compare(){
 const [split,select]=useState<Split>('test')
 const q=useReports('models','metrics')
 if(!q.data)return <Notice {...q}/>
 const {models,metrics}=q.data
 const base=metrics.metrics.dummy_regressor[split]?.mae_usd
 const score=(m:Model)=>metrics.metrics[m.model_id][split]
 return <><div className="line"><Tabs<Split> items={{train:'Обучение',validation:'Проверка',test:'Тест'}} value={split} onChange={select}/><span>{fmt(metrics.rows[split])} объявлений</span></div>
 <p>CatBoost выбрана по минимальной MAE на проверке до независимой оценки на тесте. Меньше MAE и RMSE — лучше. Прочерк означает отсутствие измерения.</p>
 <div className="grid">{(['mae_usd','rmse_usd'] as const).map((key,i)=><Panel key={key} title={i?'RMSE, USD':'MAE, USD'}><Chart horizontal label={i?'RMSE':'MAE'} unit=" USD" data={models.map(m=>({label:m.model_name,value:score(m)?.[key]??null,color:palette[m.model_id]}))}/></Panel>)}</div>
 <Panel title="Качество прогнозов"><ReadMore topic="quality">Формулы и интерпретация метрик</ReadMore>
 <Table head={['Модель','MAE','RMSE','R²','MAPE, %','Медиана |ошибки|','Снижение MAE к базовой модели']} rows={models.map(m=>{
 const s=score(m)
 return [m.model_name,usd(s?.mae_usd),usd(s?.rmse_usd),fmt(s?.r2,4),fmt(s?.mape_percent,2),usd(s?.median_absolute_error_usd),base&&s&&m.model_id!=='dummy_regressor'?fmt((1-s.mae_usd/base)*100,2)+'%':'—']
 })}/></Panel>
 <Panel title="Диапазон и смещение"><Table head={['Модель','Минимум','Максимум','Отрицательные','Доля, %','Средняя ошибка со знаком']} rows={models.map(m=>{
 const s=score(m);return [m.model_name,usd(s?.min_usd),usd(s?.max_usd),fmt(s?.negative_count),fmt(s?.negative_percent,3),usd(s?.mean_signed_error_usd)]
 })}/></Panel>
 <ReadMore topic="models">Как работают четыре модели</ReadMore><div className="grid">{models.map(m=><Panel key={m.model_id} title={m.model_name} action={m.is_primary?<em>Основная</em>:null}><p>{principles[m.model_id]}</p><small>{m.version} · {fmt(m.bytes)} байт · загрузка {fmt(m.load_seconds*1000,2)} мс</small></Panel>)}</div></>
}
export function Dataset(){
 const q=useReports('analytics','metrics')
 if(!q.data)return <Notice {...q}/>
 const {analytics:{dataset:d},metrics}=q.data
 const graphs:[string,Bucket[],boolean?,boolean?][]=[
 ['Цена, USD',d.price_usd],['Пробег, мили',d.odometer_miles],['Год выпуска',d.year],
 ['Медианная цена по годам',d.year,true],['Медианная цена по пробегу',d.odometer_miles,true],
 ['Пропуски категорий',Object.entries(d.unknown).map(([k,count])=>({label:names[k],count,median_price:null})),false,true],
 ['Популярные марки',d.top_20_manufacturers,false,true],['Медианная цена популярных марок',d.top_20_manufacturers,true,true]]
 return <><div className="grid"><Panel title="Подготовка объявлений"><Source/>
 <p>Удалены точные повторы и некорректные значения, нормализованы категории. В выборке осталось {fmt(d.total_rows)} объявлений.</p>
 <p>Для защиты от утечки данных связанные объявления с общим пригодным VIN или совпадающими маркой, моделью, годом и пробегом попадали в одну группу. Разделение случайное, перенос на новые периоды не проверялся.</p><ReadMore topic="source">Исследование</ReadMore><ReadMore topic="clean">Фильтры очистки</ReadMore><ReadMore topic="method">Проверки пересечений</ReadMore></Panel>
 <Panel title="Разделение выборки"><SplitChart rows={metrics.rows}/></Panel></div>
 <div className="grid">{graphs.map(([title,buckets,median,horizontal])=><Panel key={title} title={title}>
 <p>{median?'Медиана делит цены группы пополам. Различия могут отражать и состав автомобилей в группе.':title==='Пропуски категорий'?'Показано число строк с меткой unknown («неизвестно») для каждого поля.':'Высота или длина столбца показывает число объявлений после очистки.'}</p><Chart horizontal={horizontal} line={median&&!horizontal} height={horizontal?Math.max(300,buckets.length*26+60):270} data={buckets.map(b=>({label:b.label,value:median?b.median_price:b.count}))} label={median?'Медиана, USD':'Объявления'}/>
 </Panel>)}</div></>
}
export function Importance(){
 const [model,select]=useState<'catboost'|'random_forest'>('catboost')
 const q=useReports('feature-importance')
 if(!q.data)return <Notice {...q}/>
 const info=q.data['feature-importance']
 const values=(model==='catboost'?info.catboost.ranking.map(r=>[r.feature,r.percent] as const):
 Object.entries(info.random_forest.original).map(([k,v])=>[k,v*100] as const)).sort((a,b)=>b[1]-a[1])
 return <><Tabs items={{catboost:'CatBoost',random_forest:'Random Forest'}} value={model} onChange={select}/>
 <Panel title={info[model].method}><p>{info.explanation}</p><p>{model==='catboost'?'CatBoost оценивает, насколько меняются прогнозы при разделениях по признаку.':'Лес учитывает снижение неоднородности цен при разделениях. Вклады индикаторов складываются для исходного поля.'}</p><ReadMore topic="features">Таблица признаков</ReadMore><Chart horizontal height={510} unit="%" label="Доля важности, %" data={values.map(([k,value])=>({label:names[k],value,color:palette[model]}))}/>
 <Table head={['Место','Признак','Поле','Доля, %']} rows={values.map(([k,v],i)=>[i+1,names[k],k,fmt(v,3)])}/></Panel></>
}
const paramNames:Record<string,string>={iterations:'Лимит итераций',depth:'Глубина',learning_rate:'Темп обучения',loss_function:'Функция потерь',eval_metric:'Метрика проверки',random_seed:'Начальное значение',thread_count:'Потоки',task_type:'Устройство',l2_leaf_reg:'Регуляризация L2',allow_writing_files:'Запись файлов',verbose:'Шаг вывода',counter_calc_method:'Подсчёт категорий',use_best_model:'Лучшая модель',early_stopping_rounds:'Шаги без улучшения'}
export function Training(){
 const [metric,select]=useState<'MAE'|'RMSE'>('MAE')
 const q=useReports('training-history')
 if(!q.data)return <Notice {...q}/>
 const d=q.data['training-history']
 const series=d.history.learn[metric].map((train,i)=>({i,Train:train,Validation:d.history.validation[metric][i]}))
 return <><Panel title="CatBoost · ошибка по итерациям" action={<Tabs items={{MAE:'MAE',RMSE:'RMSE'}} value={metric} onChange={select}/>}>
 <p>Градиентный бустинг последовательно добавляет деревья, исправляя ошибки ансамбля. Лучшая итерация выбиралась по MAE на проверке. Если ошибка обучения продолжает падать, а проверочная растёт, модель может запоминать особенности обучающих строк. Нумерация с нуля.</p>
 <div className="chart tall"><ResponsiveContainer><LineChart data={series} margin={{right:25,top:25}}>
 <CartesianGrid stroke="var(--border)" strokeDasharray="4 4"/><XAxis {...axis} dataKey="i" type="number" domain={['dataMin','dataMax']}/><YAxis {...axis} domain={['auto','auto']}/>
 <Tooltip {...tip} labelFormatter={v=>'Итерация '+v} formatter={v=>usd(Number(v))}/><Legend/>
 {['Train','Validation'].map((k,i)=><Line key={k} dataKey={k} name={i?'Проверка':'Обучение'} stroke={i?colors[3]:colors[1]} strokeWidth={2} dot={false} isAnimationActive={false}/>)}
 <ReferenceLine x={d.best_iteration} stroke="#f3aa61" strokeDasharray="5 4" label={{value:'Лучшая '+d.best_iteration,position:'insideTopRight',fill:'#ed9a46'}}/>
 <Brush dataKey="i" height={22} stroke={colors[2]} fill="var(--panel)"/>
 </LineChart></ResponsiveContainer></div>
 <div className="params">{Object.entries({'Итерации':d.iterations_run,'Лучшая итерация':d.best_iteration,'Деревья':d.tree_count,'Время':fmt(d.fit_seconds,2)+' с'}).map(([k,v])=><div key={k}>{k}<b>{v}</b></div>)}</div>
 <p>Досрочная остановка (Early Stopping) завершает обучение после {d.fit_params.early_stopping_rounds} шагов без улучшения. {d.stop_reason==='iteration_limit'?'Достигнут лимит итераций. Досрочная остановка не сработала.':'Сработала досрочная остановка.'} Для остальных моделей таких кривых в отчёте нет.</p></Panel>
 <Panel title="Параметры обучения"><div className="params">{Object.entries({...d.params,...d.fit_params}).map(([k,v])=><div key={k} title={k}>{paramNames[k]??k}<b>{typeof v==='boolean'?(v?'Да':'Нет'):String(v)}</b></div>)}</div></Panel></>
}
export function Errors(){
 const [model,select]=useState('catboost')
 const q=useReports('models','metrics','analytics')
 if(!q.data)return <Notice {...q}/>
 const {analytics:a,metrics,models}=q.data
 const errors=a.test_errors[model]
 if(!errors)return <Empty/>
 const points=a.test_actual_vs_predicted.map(p=>({x:p.actual_usd,y:p[model]}))
 const lower=Math.floor(Math.min(0,...points.map(p=>p.y))/10000)*10000
 const upper=Math.ceil(Math.max(...points.flatMap(p=>[p.x,p.y]))/10000)*10000
 const groups=Object.entries(errors.groups.price)
 return <><Tabs items={Object.fromEntries(models.map(m=>[m.model_id,m.model_name]))} value={model} onChange={select}/>
 <Panel title="Фактическая цена и прогноз">
 <p>На графике {fmt(points.length)} сохранённых точек. Метрики и распределения рассчитаны на полном тесте из {fmt(metrics.rows.test)} объявлений. Выше диагонали — переоценка, ниже — недооценка.</p><ReadMore topic="quality">Что такое остатки и смещение</ReadMore>
 <div className="chart tall"><ResponsiveContainer><ScatterChart margin={{top:10,right:22,bottom:15}}>
 <CartesianGrid stroke="var(--border)" strokeDasharray="3 4"/>
 <XAxis {...axis} type="number" name="Цена" dataKey="x" domain={[lower,upper]} tickFormatter={v=>fmt(v/1000)+' тыс.'}/>
 <YAxis {...axis} type="number" name="Прогноз" dataKey="y" domain={[lower,upper]} tickFormatter={v=>fmt(v/1000)+' тыс.'}/>
 <Tooltip {...tip} formatter={v=>usd(Number(v))}/><Legend/>
 <ReferenceLine segment={[{x:lower,y:lower},{x:upper,y:upper}]} stroke="#f4aa59" strokeDasharray="6 4" strokeWidth={2}/>
 <Scatter name="X — цена, Y — прогноз (USD) · пунктир y = x" data={points} fill={palette[model]} fillOpacity={.72} isAnimationActive={false}/>
 </ScatterChart></ResponsiveContainer></div></Panel>
 <div className="grid">{(['absolute_usd','relative_percent'] as const).map((k,i)=>{
 const h=errors.distribution[k],limits=h.upper_bounds_inclusive
 return <Panel key={k} title={i?'Относительная ошибка, %':'Абсолютная ошибка, USD'}>
 <Chart label="Число прогнозов" data={h.histogram_counts.map((value,j)=>({label:j<limits.length?(j?limits[j-1]+'–':'≤')+limits[j]:'>'+limits[j-1],value,color:palette[model]}))}/>
 <p>Верхняя граница включена. Доли накопительно</p>
 <div className="params">{limits.map((v,j)=><div key={v}>≤ {fmt(v)}{i?'%':' USD'}<b>{fmt(h.cumulative_percent[j],2)}%</b></div>)}</div></Panel>
 })}</div>
 <Panel title="Ошибки по цене объявления"><p>Смещение — прогноз минус цена. Положительное значение означает завышение. Верхняя граница включена только в последнем сегменте.</p>
 <Table head={['Цена, USD','Объявлений','MAE','RMSE','MAPE, %','Смещение']} rows={groups.map(([k,g])=>[k,fmt(g.count),usd(g.metrics?.mae_usd),usd(g.metrics?.rmse_usd),fmt(g.metrics?.mape_percent,2),usd(g.metrics?.mean_signed_error_usd)])}/></Panel>
 <Panel title="Сравнение MAE на тесте"><Chart horizontal unit=" USD" label="MAE, USD" data={models.map(m=>({label:m.model_name,value:metrics.metrics[m.model_id].test?.mae_usd??null,color:palette[m.model_id]}))}/></Panel></>
}
