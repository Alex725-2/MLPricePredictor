// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import {facts} from '../src/Lessons'
import {existsSync} from 'node:fs'
import {afterEach,beforeEach,describe,it,expect,vi} from 'vitest'
import {cleanup,fireEvent,render,screen,waitFor,within} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {MemoryRouter} from 'react-router-dom'
import App from '../src/App'
import {csv} from '../src/Predict'
import {val} from '../src/ui'
import {request,type Result} from '../src/api'

const car={manufacturer:'toyota',model:'camry',year:2015,odometer:145400}
const models=['DummyRegressor','Linear Regression','Random Forest','CatBoost'].map((model_name,i)=>({
 model_name,model_id:['dummy_regressor','linear_regression','random_forest','catboost'][i],is_primary:i===3
}))
const features=Object.keys(car).map(name=>({name,required:true,type:name==='year'?'integer':name==='odometer'?'number':'string',
 bounds:name==='year'?[1990,2027]:name==='odometer'?[1,500000]:null,max_length:128}))
const single={features:car,request_id:'abc-123',prediction_ms:14,currency:'USD',limitations:['Цена объявления'],warnings:['Новая категория'],model_version:'1.0',
 predictions:models.map((m,i)=>({...m,is_valid:i!==3,raw_prediction_usd:i===3?-1:100+i,prediction_usd:i===3?null:100+i,warning:i===3?'Неположительная цена':null}))}
const score={mae_usd:700,rmse_usd:1000,r2:.7,mape_percent:12}
const responses:Record<string,unknown>={
 features,examples:{rows:[{features:car},{features:{...car,model:'other'}}]},models,
 predict:single,'predict/batch':{...single,results:[single,single]},
 metrics:{primary_model:'catboost',rows:{train:100,validation:40,test:50},metrics:Object.fromEntries(models.map((m,i)=>[m.model_id,{train:i?score:null,validation:{...score,mae_usd:777},test:score}]))},
 'training-history':{tree_count:1},
 'feature-importance':{catboost:{method:'PredictionValuesChange',ranking:[{feature:'model',percent:50}]},random_forest:{method:'MeanDecreaseImpurity',original:{model:.3}}},
 'history?page=1&page_size=10':{page:1,page_size:10,total:12,items:[{...single,id:'first',created_utc:'2026-01-01'}]},
 'history?page=2&page_size=10':{page:2,page_size:10,total:12,items:[{...single,id:'last',created_utc:'2026-02-01',features:{...car,model:'second'}}]},
 'history/last':{...single,id:'last',model_versions:{catboost:'v-test'},created_utc:'2026-02-01'}
}
function reply(url:string){
 return Promise.resolve(Response.json(responses[url.replace('/api/v1/','')]??{status:'ok'}))
}
const fetchMock=vi.fn((url:string,_options?:RequestInit)=>reply(url))
const visit=(path:string)=>render(<MemoryRouter initialEntries={[path]}><App/></MemoryRouter>)
beforeEach(()=>{
 vi.stubGlobal('localStorage',{getItem:()=>null,setItem:vi.fn()})
 vi.stubGlobal('fetch',fetchMock)
 vi.stubGlobal('scrollTo',()=>{})
 vi.stubGlobal('ResizeObserver',class {observe(){} disconnect(){} unobserve(){}})
})
afterEach(()=>{cleanup();vi.unstubAllGlobals();fetchMock.mockReset()})
const posts=()=>fetchMock.mock.calls.filter(([,opt])=>opt?.method==='POST')
const sidebar=()=>within(screen.getByRole('complementary'))
const navGroup=(name:string)=>sidebar().getByRole('button',{name})
const groupNames=['ML (Machine Learning)','Аналитика','LLM и RAG','MCP','Проект']

describe('Группы бокового меню',()=>{
 it.each([
  ['/predict','ML (Machine Learning)','Прогноз цены'],
  ['/models','Аналитика','Сравнение моделей'],
  ['/rag','LLM и RAG','RAG Assistant'],
  ['/mcp','MCP','MCP Explorer'],
  ['/guide?topic=features','Проект','Как это работает'],
 ])('раскрывает группу и выделяет страницу по прямому адресу %s',async(path,group,label)=>{
  visit(path)
  expect(await screen.findByRole('heading',{name:label,level:1})).toBeInTheDocument()
  for(const name of groupNames){
   expect(navGroup(name)).toHaveAttribute('aria-expanded',String(name===group))
  }
  const active=sidebar().getByRole('link',{name:label})
  expect(active).toHaveAttribute('href',path.split('?')[0])
  expect(active).toHaveAttribute('aria-current','page')
 })
 it('переключает группы с клавиатуры и позволяет закрыть все группы',async()=>{
  visit('/architecture')
  const user=userEvent.setup()
  const mcp=navGroup('MCP')
  mcp.focus()
  await user.keyboard('{Enter}')
  expect(mcp).toHaveFocus()
  expect(mcp).toHaveAttribute('aria-expanded','true')
  expect(navGroup('Проект')).toHaveAttribute('aria-expanded','false')
  expect(sidebar().queryByRole('link',{name:'Архитектура'})).not.toBeInTheDocument()
  expect(sidebar().getByRole('link',{name:'MCP Explorer'})).toBeVisible()
  await user.keyboard(' ')
  for(const name of groupNames){
   expect(navGroup(name)).toHaveAttribute('aria-expanded','false')
  }
  expect(sidebar().queryByRole('link',{name:'MCP Explorer'})).not.toBeInTheDocument()
  await user.click(navGroup('Проект'))
  expect(sidebar().getByRole('link',{name:'Архитектура'})).toHaveAttribute('aria-current','page')
 })
 it('раскрывает группу при переходе через ссылку вне списка групп',async()=>{
  visit('/architecture')
  await userEvent.click(navGroup('MCP'))
  await userEvent.click(sidebar().getByRole('link',{name:'MLPricePredictor'}))
  expect(navGroup('MCP')).toHaveAttribute('aria-expanded','false')
  expect(navGroup('ML (Machine Learning)')).toHaveAttribute('aria-expanded','true')
  expect(sidebar().getByRole('link',{name:'Обзор'})).toHaveAttribute('aria-current','page')
 })
})

describe('Профилирование и оптимизация',()=>{
 it('открывается из меню и показывает результаты двух разных экспериментов',async()=>{
  visit('/architecture')
  const name='Профилирование и оптимизация'
  const link=screen.getByRole('link',{name})
  expect(link).toHaveAttribute('href','/profiling')
  await userEvent.click(link)
  expect(link).toHaveAttribute('aria-current','page')
  expect(screen.getByRole('heading',{name,level:1})).toBeInTheDocument()
  await screen.findByText('87,8%',{}, {timeout:5000})
  for(const value of ['78,2%','20,40 МиБ','768 МиБ','575,78 МиБ','48/48','103/103','Без увеличения тарифа VPS',
    '144,61 МиБ','17,61 МиБ','80,53 МиБ','17,55 МиБ']){
   expect(screen.getByText(value)).toBeVisible()
  }
  await userEvent.click(screen.getByRole('link',{name:'Архитектура'}))
  expect(screen.queryByText('87,8%')).not.toBeInTheDocument()
 })
 it('открывается по адресу, переключает замеры и ссылается на файлы проекта',async()=>{
  visit('/profiling')
  expect(await screen.findByText(/memory.current · 440,41/)).toBeVisible()
  expect(screen.getByText(/Файлы · file · 149,16/)).toBeVisible()
  const second=screen.getByRole('button',{name:'Второй замер'})
  await userEvent.click(second)
  expect(second).toHaveAttribute('aria-pressed','true')
  expect(screen.getByText(/memory.current · 396,66/)).toBeVisible()
  expect(screen.getByText(/Файлы · file · 105,41/)).toBeVisible()
  expect(screen.getByText(/Процессы · anon · 285,36/)).toBeVisible()
  const links=document.querySelectorAll<HTMLAnchorElement>('.profiling a')
  expect(links).toHaveLength(8)
  for(const a of links){
   expect(a.href).toMatch(/^https:\/\/github\.com\/Alex725-2\/MLPricePredictor(\/|$)/)
   if(a.href.includes('/blob/'))expect(existsSync('../'+a.pathname.split('/').slice(5).join('/'))).toBe(true)
  }
  expect(fetchMock.mock.calls.every(([url])=>['/health','/ready'].includes(url))).toBe(true)
 })
})
describe('Руководство',()=>{
 it('открывает главы из меню и ведёт к существующим файлам проекта',async()=>{
  visit('/architecture')
  expect(screen.getByText('MCP Client', {exact:true})).toBeVisible()
  await userEvent.click(screen.getByRole('link',{name:'Как это работает'}))
  const links=document.querySelectorAll<HTMLAnchorElement>('.chapters a')
  expect(links).toHaveLength(10)
  for(const link of links){
   await userEvent.click(link)
   expect(link).toHaveAttribute('aria-current','page')
   expect(document.querySelector('.chapter h2')).toBeTruthy()
   for(const a of document.querySelectorAll<HTMLAnchorElement>('.chapter a[href*="/blob/main/"]')){
    expect(existsSync('../'+a.href.split('/blob/main/')[1])).toBe(true)
   }
  }
  expect(screen.getByRole('link',{name:/Открыть MCP Explorer/})).toHaveAttribute('href','/mcp')
  expect(screen.getByRole('link',{name:/Открыть AI Agent/})).toHaveAttribute('href','/agent')
  await userEvent.click(screen.getByRole('link',{name:/Технологический стек/}))
  expect(screen.getAllByText('· '+facts.versions.python)).toHaveLength(2)
 })
 it('сверяет баланс строк, пересечения и сводки моделей',()=>{
  expect(Object.values(facts.removed).reduce((a,b)=>a+b,0)).toEqual(facts.initial-facts.final)
  expect(Object.values(facts.rows).reduce((a,b)=>a+b,0)).toEqual(facts.final)
  expect(Object.values(facts.checks).flatMap(v=>Object.values(v))).toEqual(Array(12).fill(0))
  expect(Object.keys(facts.runs)).toHaveLength(4)
  for(const run of Object.values(facts.runs))for(const number of Object.values(run))expect(number).toBeGreaterThan(0)
 })
 it('открывает главу по прямой ссылке и показывает все признаки',()=>{
  visit('/guide?topic=features')
  expect(screen.getAllByRole('row')).toHaveLength(14)
  expect(screen.getByText('odometer')).toBeVisible()
 })
})
const selectExample=async()=>userEvent.selectOptions(await screen.findByLabelText('Пример 1'),'0')
describe('ML (Machine Learning)',()=>{
 it('возвращает фокус после закрытия меню клавишей Escape',async()=>{
  vi.stubGlobal('matchMedia',()=>({addEventListener:vi.fn(),removeEventListener:vi.fn()}))
  visit('/architecture')
  const menu=screen.getByLabelText('Открыть меню')
  await userEvent.click(menu)
  expect(screen.getByLabelText('Закрыть меню')).toHaveFocus()
  await userEvent.keyboard('{Escape}')
  expect(menu).toHaveFocus()
 })
 it('навигация и тема',async()=>{
  visit('/architecture')
  await userEvent.click(navGroup('ML (Machine Learning)'))
  await userEvent.click(screen.getByRole('link',{name:'Прогноз цены'}))
  expect(await screen.findByLabelText('Пример 1')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button',{name:'Светлая тема'}))
  expect(document.documentElement.dataset.theme).toBe('light')
 })
 it('проверяет обязательность, границы и пробелы до POST',async()=>{
  visit('/predict')
  const button=await screen.findByRole('button',{name:'Рассчитать цену'})
  await userEvent.click(button)
  expect(posts()).toHaveLength(0)
  await selectExample()
  for(const [label,value] of [[/Год выпуска/,'1989'],[/Пробег/,'500001'],[/Марка/,'   ']] as const){
   const input=screen.getByLabelText(label)
   fireEvent.change(input,{target:{value}})
   expect(input).toBeInvalid()
   await userEvent.click(button)
   await selectExample()
  }
  expect(posts()).toHaveLength(0)
 })
 it('загружает пример, редактирует и показывает четыре модели и предупреждения',async()=>{
  visit('/predict');await selectExample()
  const model=screen.getByLabelText(/Модель/)
  expect(model).toHaveValue('camry')
  fireEvent.change(model,{target:{value:'new'}})
  await userEvent.click(screen.getByRole('button',{name:'Рассчитать цену'}))
  expect(await screen.findByText('Новая категория')).toBeVisible()
  expect(screen.getByText('Неположительная цена')).toBeVisible()
  expect(screen.getAllByText('Нет оценки').length).toBeGreaterThan(0)
  models.forEach(m=>expect(screen.getByText(m.model_name)).toBeInTheDocument())
  expect(posts()).toHaveLength(1)
  expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({...car,model:'new'})
 })
 it('редактирует пакет и отправляет ровно один запрос',async()=>{
  visit('/batch')
  await userEvent.click(await screen.findByText('Добавить автомобиль'))
  await userEvent.click(screen.getByLabelText('Удалить автомобиль 2'))
  await userEvent.click(screen.getByText('Загрузить все примеры'))
  await userEvent.click(screen.getByText('Рассчитать пакет (2)'))
  expect(await screen.findByText('CSV')).toBeVisible()
  expect(posts()).toHaveLength(1)
  expect(posts()[0][0]).toBe('/api/v1/predict/batch')
  expect(JSON.parse(String(posts()[0][1]?.body)).vehicles).toHaveLength(2)
 })
 it('сохраняет диагностическое значение и защищает CSV от формул',()=>{
  const text=csv([{...single,features:{...car,model:'=1+1'}}] as Result[])
  expect(text).toContain("'=1+1")
  expect(text).toContain('"";"-1";"false"')
  expect(val(undefined)).toBe('Нет оценки')
 })
 it('пагинация и просмотр записи истории',async()=>{
  visit('/history')
  await userEvent.click(await screen.findByLabelText('Далее'))
  expect(await screen.findByText('second')).toBeVisible()
  await userEvent.click(screen.getByText('Подробнее'))
  expect(await screen.findByText('v-test')).toBeInTheDocument()
 })
 it('загрузка и пустой список',async()=>{
  fetchMock.mockImplementation(url=>url.includes('history')?Promise.resolve(Response.json({items:[],total:0,page_size:10})):reply(url))
  visit('/history')
  expect(screen.getByText('Загрузка данных…')).toBeVisible()
  expect(await screen.findByText('Прогнозов пока нет')).toBeVisible()
 })
 it('отменяет загрузку при уходе',async()=>{
  fetchMock.mockImplementation(()=>new Promise(()=>{}))
  const view=visit('/history')
  const signal=fetchMock.mock.calls.find(([u])=>u.includes('history'))?.[1]?.signal
  view.unmount()
  expect(signal?.aborted).toBe(true)
 })
})
describe('Аналитика',()=>{
 it('переключает выборки и сохраняет пропуски',async()=>{
  visit('/models')
  await userEvent.click(await screen.findByText('Проверка'))
  expect(screen.getAllByText('$777,00')).toHaveLength(4)
  await userEvent.click(screen.getByRole('button',{name:'Обучение'}))
  expect(screen.getAllByText('$700,00')).toHaveLength(3)
 })
 it('переключает метод важности',async()=>{
  visit('/importance')
  expect(await screen.findByText('PredictionValuesChange')).toBeVisible()
  await userEvent.click(screen.getByText('Random Forest'))
  expect(screen.getByText('MeanDecreaseImpurity')).toBeVisible()
 })
})
it.each([422,502,503,504])('обрабатывает ProblemDetails %i без повторной отправки',async status=>{
 fetchMock.mockResolvedValueOnce(Response.json({title:'Ошибка',correlation_id:'trace-id'},{status}))
 await expect(request('/api/v1/predict',new AbortController().signal,car)).rejects.toThrow(new RegExp(status+'.*trace-id'))
 expect(posts()).toHaveLength(1)
})
it('показывает ошибку сервиса в интерфейсе',async()=>{
 fetchMock.mockImplementation(url=>url.includes('history')?Promise.resolve(Response.json({title:'Ошибка'},{status:503})):reply(url))
 visit('/history')
 await waitFor(()=>expect(screen.getByRole('alert')).toHaveTextContent('503'))
})
