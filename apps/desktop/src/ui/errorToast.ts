import { ElMessage } from 'element-plus'
import { h } from 'vue'
import ErrorToastContent from './ErrorToastContent.vue'
import { isRestartNoise } from '../shell/restartQuiet'

/** `error` lets expected failures during a planned backend restart stay silent. */
export function showErrorToast(message: string, error?: unknown) {
  if (isRestartNoise(error ?? message)) return
  ElMessage({
    type: 'error',
    message: h(ErrorToastContent, { message }),
    duration: 8000,
    showClose: true,
  })
}
