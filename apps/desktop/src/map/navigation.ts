import Interaction from 'ol/interaction/Interaction'
import type MapBrowserEvent from 'ol/MapBrowserEvent'
import type View from 'ol/View'
import type RenderEvent from 'ol/render/Event'
import { getRenderPixel } from 'ol/render'

/** Runs before editing interactions so temporary navigation never changes geometry. */
export class MapRotation extends Interaction {
  private previousAngle: number | undefined
  private rotatingView: View | undefined

  constructor(private enabled: () => boolean) {
    super()
  }

  finish() {
    this.rotatingView?.endInteraction(0)
    this.rotatingView = undefined
    this.previousAngle = undefined
  }

  override handleEvent(event: MapBrowserEvent) {
    if (!this.enabled() && !this.rotatingView) return true
    const pointer = event.originalEvent as PointerEvent
    if (event.type === 'pointerdown' && pointer.button === 0) {
      const view = event.map.getView()
      view.cancelAnimations()
      this.rotatingView = view
      view.beginInteraction()
      this.previousAngle = this.angle(event)
    } else if (event.type === 'pointerdrag' && this.rotatingView) {
      const angle = this.angle(event)
      if (angle !== undefined && this.previousAngle !== undefined) {
        const delta = angle - this.previousAngle
        this.rotatingView.adjustRotation(Math.atan2(Math.sin(delta), Math.cos(delta)))
      }
      this.previousAngle = angle
    } else if (event.type === 'pointerup') this.finish()
    // Block selection, drawing, translation and panning for the whole gesture.
    return false
  }

  private angle(event: MapBrowserEvent) {
    const size = event.map.getSize()
    if (!size) return undefined
    const x = event.pixel[0] - size[0] / 2
    const y = event.pixel[1] - size[1] / 2
    return Math.hypot(x, y) < 12 ? undefined : Math.atan2(y, x)
  }
}

/** Clip in viewport pixels, including when OL rotates/scales the layer canvas. */
export function clipSwipe(event: RenderEvent, axis: 'vertical' | 'horizontal', fraction: number) {
  const context = event.context
  const size = event.frameState?.size
  if (!context || !('clip' in context) || !size || !event.inversePixelTransform) return false
  const width = axis === 'vertical' ? size[0] * fraction : size[0]
  const height = axis === 'horizontal' ? size[1] * fraction : size[1]
  const corners = [
    [0, 0],
    [width, 0],
    [width, height],
    [0, height],
  ].map((pixel) => getRenderPixel(event, pixel))
  context.save()
  context.beginPath()
  context.moveTo(corners[0][0], corners[0][1])
  corners.slice(1).forEach(([x, y]) => context.lineTo(x, y))
  context.closePath()
  context.clip()
  return true
}
