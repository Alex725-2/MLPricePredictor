import {readFileSync} from 'node:fs'

// В браузер передаём только сводные показатели, без строк объявлений и примеров.
const read=(path:string)=>readFileSync(new URL('../'+path,import.meta.url),'utf8')
const report=(name:string)=>JSON.parse(read('docs/'+name+'_report.json'))
const split=report('dataset_split')
const linear=report('linear_regression')
const comparison=report('model_comparison')
const quality=report('data_quality')
const pkg=JSON.parse(read('frontend/package.json'))
const versions:Record<string,string>={
 ...pkg.dependencies,...pkg.devDependencies,
 ...Object.fromEntries(read('requirements-lock.txt').split(/\r?\n/).filter(s=>s.includes('==')).map(s=>s.split('=='))),
 python:linear.versions.python
}
for(const file of ['backend/MLPricePredictor.Api/MLPricePredictor.Api','tests/MLPricePredictor.Api.Tests/MLPricePredictor.Api.Tests']){
 for(const [,name,version] of read(file+'.csproj').matchAll(/PackageReference Include="([^"]+)" Version="([^"]+)"/g))versions[name]=version
}
const runs:Record<string,{seconds:number;bytes:number;validation:number;test:number}>={}
for(const [id,run] of Object.entries({dummy_regressor:linear.dummy_regressor,linear_regression:linear.linear_regression,random_forest:report('random_forest').random_forest,catboost:report('catboost').training})){
 const scores=comparison.metrics[id]
 runs[id]={seconds:run.fit_seconds,bytes:comparison.performance[id].bytes,validation:scores.validation.mae_usd,test:scores.test.mae_usd}
}
export const study={
 versions,runs,removed:quality.removed as Record<string,number>,initial:Number(quality.initial_rows),final:Number(quality.final_rows),
 checks:split.intersections as Record<string,Record<string,number>>,rows:comparison.rows as Record<string,number>
}
