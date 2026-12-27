import {defineConfig, loadEnv} from 'vite'
import react from '@vitejs/plugin-react'
import {readFileSync} from 'node:fs'
import {study} from './study'

// Только сводка исходных объявлений. В API нет периода и объёма до очистки.
const quality = JSON.parse(readFileSync(new URL('../docs/data_quality_report.json', import.meta.url), 'utf8'))
export default defineConfig(({mode}) => {
  const target = loadEnv(mode, process.cwd(), 'BACKEND_').BACKEND_URL || 'http://127.0.0.1:5000'
  const server = {host:'localhost',port:5173,strictPort:true,
    proxy:{'/api/v1/rag':{target,changeOrigin:false},
      ...Object.fromEntries(['/api','/health','/ready'].map(path=>[path,{target,changeOrigin:true}]))}}
  return {plugins:[react()],server,preview:server,
    build:{rollupOptions:{output:{manualChunks(id){
      if(!id.includes('node_modules'))return
      if(id.includes('/recharts/'))return 'charts'
      if(/\/(react|react-dom|react-router|react-router-dom|scheduler)\//.test(id))return 'react'
      return 'vendor'
    }}}},
    define:{__STUDY__:JSON.stringify(study),__SOURCE__:JSON.stringify({count:quality.initial_rows,...quality.before.posting_date_utc})}}
})
