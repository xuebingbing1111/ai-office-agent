import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import './style.css'
import App from './App.vue'
// 创建 Vue 应用，注册 Element Plus 后挂载到 index.html 的 #app。
createApp(App).use(ElementPlus).mount('#app')
