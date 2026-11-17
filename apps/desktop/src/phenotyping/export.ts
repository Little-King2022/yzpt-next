export function downloadCsv(filename: string, rows: (string | number | null | undefined)[][]) {
  const cell = (value: string | number | null | undefined) => {
    const text = value === null || value === undefined ? '' : String(value)
    const safe = typeof value === 'string' && /^[=+@\-\t\r]/.test(text) ? `'${text}` : text
    return `"${safe.replaceAll('"', '""')}"`
  }
  const content = rows.map((row) => row.map(cell).join(',')).join('\r\n')
  const url = URL.createObjectURL(new Blob(['\uFEFF', content], { type: 'text/csv;charset=utf-8' }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Resolve CSS variables/currentColor before serializing a standalone SVG for Canvas. */
export async function downloadChartPng(svg: SVGSVGElement, filename: string): Promise<void> {
  const clone = svg.cloneNode(true) as SVGSVGElement
  const properties = [
    'fill',
    'fill-opacity',
    'stroke',
    'stroke-width',
    'stroke-opacity',
    'stroke-dasharray',
    'font-family',
    'font-size',
    'font-weight',
    'color',
    'opacity',
    'text-anchor',
  ]
  const sourceElements = [svg, ...svg.querySelectorAll<SVGElement>('*')]
  const targetElements = [clone, ...clone.querySelectorAll<SVGElement>('*')]
  sourceElements.forEach((source, index) => {
    const styles = getComputedStyle(source)
    for (const property of properties)
      targetElements[index].style.setProperty(property, styles.getPropertyValue(property))
  })
  const viewBox = svg.viewBox.baseVal
  const width = viewBox.width || svg.clientWidth
  const height = viewBox.height || svg.clientHeight
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  clone.setAttribute('width', String(width))
  clone.setAttribute('height', String(height))
  const sourceUrl = URL.createObjectURL(
    new Blob([new XMLSerializer().serializeToString(clone)], {
      type: 'image/svg+xml;charset=utf-8',
    }),
  )
  let outputUrl = ''
  try {
    const image = new Image()
    image.src = sourceUrl
    await image.decode()
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(width * 2)
    canvas.height = Math.round(height * 2)
    const context = canvas.getContext('2d')
    if (!context) throw new Error('Canvas unavailable')
    context.fillStyle =
      getComputedStyle(svg.closest('.ph-card') || svg).backgroundColor || '#ffffff'
    context.fillRect(0, 0, canvas.width, canvas.height)
    context.drawImage(image, 0, 0, canvas.width, canvas.height)
    const blob = await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(
        (result) => (result ? resolve(result) : reject(new Error('PNG encoding failed'))),
        'image/png',
      ),
    )
    outputUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = outputUrl
    anchor.download = filename
    anchor.click()
  } finally {
    URL.revokeObjectURL(sourceUrl)
    if (outputUrl) setTimeout(() => URL.revokeObjectURL(outputUrl), 1000)
  }
}
