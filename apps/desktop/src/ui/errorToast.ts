import { ElMessage } from 'element-plus'
import { h } from 'vue'
import ErrorToastContent from './ErrorToastContent.vue'

export function showErrorToast(message: string) {
  ElMessage({
    type: 'error',
    message: h(ErrorToastContent, { message }),
    duration: 8000,
    showClose: true,
  })
}
