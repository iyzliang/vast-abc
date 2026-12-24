import { config } from 'dotenv'
import { defineConfig } from '@tarojs/cli'

config({ path: '.env.local' })
export default defineConfig({
  projectName: 'vast-abc',
  designWidth: 750,
  deviceRatio: { 750: 1 },
  sourceRoot: 'src',
  outputRoot: 'dist',
  framework: 'react',
  compiler: 'vite',
  plugins: ['@tarojs/plugin-platform-weapp'],
  defineConstants: {
    API_ROOT: JSON.stringify(
      (process.env.VAST_API_ROOT || 'http://127.0.0.1:8000/api/v1').replace(/\/+$/, ''),
    ),
    DEV_LOGIN: JSON.stringify(
      process.argv.includes('--watch') &&
        process.env.NODE_ENV !== 'production' &&
        process.env.VAST_DEV_LOGIN === '1',
    ),
  },
  mini: {
    postcss: {
      htmltransform: { enable: false },
      pxtransform: { enable: true },
      cssModules: { enable: false },
    },
  },
})
