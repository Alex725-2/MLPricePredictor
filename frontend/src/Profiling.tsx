import {useState} from 'react'
import {ArrowUpRight} from 'lucide-react'
import {github} from './api'
import {fmt,Panel,Tabs} from './ui'
import './profiling.css'

const revision='280de974a8e817dd941dad1d02ae96f091a3c86d'
const sources=[
 ['Репозиторий',''],
 ...['scripts/vps.py','scripts/vps_remote.py','tests/test_vps_streaming.py','docs/vps.md'].map(path=>[path,'/blob/'+revision+'/'+path]),
 ['Инженерный кейс','/blob/main/docs/deploy-profiling.md'],
 ['Коммит 280de974','/commit/'+revision],
 ['Успешная сборка GitHub Actions','/actions/runs/50357625707']
]
const trials=[
 {name:'Приём и проверка файла',before:144.61,after:17.61,reduction:'87,8%'},
 {name:'Вычисление SHA-256',before:80.53,after:17.55,reduction:'78,2%'}
]
const results=[
 ...trials.map(t=>[t.reduction,t.name,'Снижение пика рабочего набора · Windows']),
 ['20,40 МиБ','Управляющий Python','Пик процесса на Linux VPS'],
 ['768 МиБ','Лимит стека','ML 512 · Сервер 192 · Интерфейс 64 МиБ'],
 ['575,78 МиБ','Среднее по стеку','10 минут наблюдения'],
 ['48/48','Прогнозы','Совпали с эталонами'],
 ['103/103','Тесты Python','На момент оптимизации'],
 ['Без доплат','Тариф VPS','Без увеличения тарифа VPS']
]
const beforeCode=`data = sys.stdin.buffer.read(size)
target.write_bytes(data)
actual = hashlib.sha256(
    target.read_bytes()
).hexdigest()`
const afterCode=`digest = hashlib.sha256()
remaining = size
while remaining:
    block = source.read(min(MIB, remaining))
    require(block, "Передача прервана")
    require(output.write(block) == len(block),
            "Неполная запись")
    digest.update(block)
    remaining -= len(block)
    del block
actual = digest.hexdigest()`

function Trials(){
 return <Panel title="Как изменился пик рабочего набора">
  <p>Windows · Python 3.12.10 · файл 64 МиБ. Каждое испытание запускали трижды, каждый раз в отдельном процессе. Пиковый рабочий набор процесса брали из поля PeakWorkingSetSize функции GetProcessMemoryInfo.</p>
  <div className="grid">
   {trials.map(t=><figure key={t.name}>
    <figcaption>{t.name} · −{t.reduction}</figcaption>
    {([['До',t.before],['После',t.after]] as const).map(([label,value])=>
     <div key={label} className="pf-row">
      <span>{label}</span><b>{fmt(value,2)} МиБ</b>
      <div className="pf-track"><div style={{width:value/150*100+'%'}}/></div>
     </div>)}
   </figure>)}
  </div>
  <p>Общая шкала от 0 до 150 МиБ. Проценты относятся только к локальным испытаниям. На Linux VPS измеряли работающий сценарий после оптимизации, без парного сравнения.</p>
 </Panel>
}

function Memory(){
 const [sample,select]=useState<'first'|'second'>('first')
 const index=sample==='first'?0:1
 const parts=[
  {name:'Процессы · anon',value:285.36,color:'var(--accent)'},
  {name:'Файлы · file',value:[149.16,105.41][index],color:'#539bff'},
  {name:'Ядро · kernel',value:5.89,color:'#ad8eff'},
  {name:'До лимита',value:[71.59,115.34][index],color:'var(--border)'}
 ]
 return <Panel title="Из чего складываются 512 МиБ ML">
  <Tabs items={{first:'Первый замер',second:'Второй замер'}} value={sample} onChange={select}/>
  <figure aria-live="polite">
   <figcaption>memory.current · {fmt([440.41,396.66][index],2)} из 512 МиБ</figcaption>
   <div className="pf-stack" aria-hidden="true">{parts.map(p=><div key={p.name} style={{width:p.value/512*100+'%',background:p.color}}/>)}</div>
   <div className="pf-key">{parts.map(p=><span key={p.name}><i style={{background:p.color}}/> {p.name} · {fmt(p.value,2)} МиБ</span>)}</div>
  </figure>
  <p>При повторной диагностике потребление снизилось с 440,41 до 396,66 МиБ. Анонимная память осталась прежней. Файловая уменьшилась со 149,16 до 105,41 МиБ, почти целиком за счёт неактивных страниц.</p>
  <p>Внутри file показатель inactive_file изменился с 88,55 до 44,78 МиБ, а active_file с 60,61 до 60,63 МиБ. Эти страницы уже входят в file. При повторном обращении они могут понадобиться снова, поэтому весь кэш нельзя считать свободным.</p>
  <p>Пик memory.peak составил 467,72 МиБ. На пике оставалось <b>44,28 МиБ</b>. Это основание сохранить лимит 512 МиБ и следить за пиками при изменении нагрузки.</p>
 </Panel>
}

const metrics=[
 ['/proc/meminfo','MemAvailable оценивает, сколько памяти доступно приложениям без подкачки. Swap хранит вытесненные страницы на диске. SwapFree показывает оставшееся место.'],
 ['/proc/self/status','VmRSS показывает резидентную память управляющего процесса, VmHWM — её максимум, RssAnon — анонимную часть. После проверки получили 20,40 МиБ, 20,40 МиБ и 9,81 МиБ соответственно.'],
 ['/proc/vmstat','Изменения pswpin и pswpout показывают чтение и запись страниц подкачки. За десять минут pswpin остался на 104, pswpout вырос с 1133 до 1284.'],
 ['/proc/pressure/memory','Memory PSI показывает долю времени ожидания памяти. some учитывает остановку хотя бы одной задачи, full — всех активных задач одновременно. К концу наблюдения обе средние за 10 секунд равнялись 0,00%.'],
 ['cgroup v2','Ядро учитывает и ограничивает ресурсы группы процессов контейнера. memory.current показывает текущее потребление, memory.peak — максимум, memory.stat — состав памяти.'],
 ['memory.events','Счётчики max, oom и oom_kill помогают отличить достижение лимита от нехватки памяти и принудительного завершения процесса механизмом OOM Killer. У всех трёх компонентов эти счётчики остались нулевыми.']
]

export default function Profiling(){
 return <div className="profiling">
  <div className="pf-intro">
   <div className="eyebrow">Инженерный кейс · личный проект</div>
   <h2>Как разместить пятый проект на одном VPS</h2>
   <p>Дважды запуску не хватало считаных мегабайт. Разберём, где Python держал лишнюю копию файла и как дождаться устойчивого запаса памяти перед запуском.</p>
  </div>
  <div className="cards">{results.map(([value,label,detail])=><article key={label}>
   <span>{label}</span><strong>{value}</strong><small>{detail}</small>
  </article>)}</div>
  <div className="grid">
   <Panel title="Почему запуск остановился дважды">
    <p>На VPS с 2 vCPU и 3915 МиБ RAM уже работали четыре проекта в 12 контейнерах. Профилю fornex-compact требовалось 768 МиБ. Ещё 512 МиБ оставляли хосту при достаточном запасе подкачки.</p>
    <p>При первом развёртывании до порога 1280 МиБ не хватило <b>18 МиБ</b>, при втором — <b>10 МиБ</b>. Отключение проверки создало бы риск вытеснения страниц и остановки соседних сервисов.</p>
   </Panel>
   <Panel title="Где возникал лишний расход">
    <p>Проверка кода выявила выделения памяти в управляющих процессах Python. Отправитель мог загрузить модель целиком. На приёмнике буфер ещё оставался в памяти, когда read_bytes() создавал вторую копию для SHA-256.</p>
    <p>Это объясняет риск кратковременного пика. По двум отказам невозможно определить, какую долю дефицита в каждый момент вызвали копии файла, а какую — колебания нагрузки хоста.</p>
   </Panel>
  </div>
  <Panel title="Один проход вместо повторного чтения файла">
   <p>Сокращённые примеры приёма модели на Python. N — размер файла, B — размер блока в 1 МиБ.</p>
   <div className="grid">{[beforeCode,afterCode].map((code,i)=><figure key={code}>
    <figcaption>{i?'После · O(B) дополнительной памяти':'До · O(N) дополнительной памяти'}</figcaption>
    <pre><code>{code}</code></pre>
   </figure>)}</div>
   <p>Отправитель читает файл блоками и передаёт их через SSH. Приёмник записывает каждый блок во временный файл .part и обновляет один объект SHA-256. Буферы, интерпретатор и состояние хеша по-прежнему занимают память.</p>
   <p>При обрыве потока, неполной записи или несовпадении хеша сценарий останавливается и убирает .part в обработчике finally. После проверки длины и SHA-256 операция replace атомарно публикует файл в том же каталоге.</p>
   <p>Если размер и хеш модели в кэше совпадают, релиз получает жёсткую ссылку на готовый файл. При успешном запуске так удалось повторно использовать 80,13 МиБ моделей.</p>
  </Panel>
  <Trials/>
  <Panel title="Когда можно запускать контейнеры">
   <p>Перед запуском проверяем диск, порт и память. При нехватке RAM серия обнуляется. Другие критические ошибки сразу останавливают развёртывание.</p>
   <ol className="pf-series" aria-label="Доступная память в МиБ перед успешным запуском">
    {[1276,1263,1296,1311,1333].map((value,i)=><li key={value} className={value<1280?'low':''}>
     <b>{value} МиБ</b>{value<1280?'Сброс серии':(i-1)+' из 3'}
    </li>)}
   </ol>
   <p>Для первого запуска при свободном Swap от 1024 МиБ порог составлял 1280 МиБ. Сценарий выдерживал паузу 2 секунды между проверками. Только три успешных замера подряд разрешили продолжить запуск.</p>
   <p>Среднее могло скрыть провал ниже порога. На ожидание отводится до 30 секунд. Монотонные часы time.monotonic() отсчитывают интервал независимо от коррекции системного времени.</p>
  </Panel>
  <Panel title="Что измеряли на Linux VPS">
   <dl className="pf-metrics">{metrics.map(([term,text])=><div key={term}><dt>{term}</dt><dd>{text}</dd></div>)}</dl>
  </Panel>
  <Memory/>
  <div className="grid">
   <Panel title="Результат развёртывания">
    <p>После двух отказов запуск прошёл со всеми защитными порогами. В GitHub Actions успешно завершились 7/7 заданий CI/CD, проверку безопасности (Security Gate) прошли 3/3 образа.</p>
    <p>Пять проектов работали одновременно в 15 контейнерах. Все 48 прогнозов совпали с эталонами. За 10 минут наблюдения стек в среднем занимал 575,78 МиБ, минимум MemAvailable составил 908,37 МиБ. Событий OOM и перезапусков не было.</p>
   </Panel>
   <Panel title="Выводы и границы измерений">
    <p>Потоковая обработка ограничивает размер временных буферов, а серия проверок помогает переждать короткий спад доступной памяти. Тариф и лимиты сохранили.</p>
    <p>Локальное сравнение не показывает экономию всего стека. Десять минут на VPS не подтверждают долговременную стабильность или работу при высокой конкурентной нагрузке. Следующий шаг — отдельно проверить длительные серии запросов, параллелизм и пики при загрузке моделей.</p>
   </Panel>
  </div>
  <Panel title="Код и материалы на GitHub">
   <div className="grid">{sources.map(([label,path])=><a key={label} href={github+path} target="_blank" rel="noreferrer">{label}<ArrowUpRight aria-hidden="true"/></a>)}</div>
  </Panel>
 </div>
}
