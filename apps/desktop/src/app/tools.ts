import type { components } from '../api/schema'
import { t, type TextKey } from './i18n'

export type Parameters = components['schemas']['Request']['params']
export type ToolId = Exclude<
  Parameters['tool'],
  'radiometric' | 'geometric' | 'registration' | 'atmospheric'
>
export function preprocessingTitle(id?: string): string {
  if (id === 'geometric' || id === 'registration' || id === 'radiometric' || id === 'atmospheric')
    return t(id)
  return id && Object.hasOwn(tools, id) ? t(tools[id as ToolId].title) : ''
}
export interface ToolField {
  key: string
  label: TextKey
  type: 'number' | 'text' | 'crs' | 'select' | 'boolean' | 'directory'
  default: string | number | boolean
  options?: { value: string; label: TextKey }[]
  min?: number
  required?: boolean
}
const options = (values: string[]) => values.map((value) => ({ value, label: value as TextKey }))
const resolution: ToolField = {
  key: 'resolution',
  label: 'resolution',
  type: 'number',
  default: 1,
  min: 0.00000001,
  required: true,
}
const crs: ToolField = {
  key: 'crs',
  label: 'crs',
  type: 'crs',
  default: 'EPSG:4326',
  required: true,
}
const resampling: ToolField = {
  key: 'resampling',
  label: 'resampling',
  type: 'select',
  default: 'nearest',
  options: options(['nearest', 'bilinear', 'cubic', 'average', 'mode']),
}
const mask: ToolField = {
  key: 'mask_outside',
  label: 'maskOutside',
  type: 'boolean',
  default: true,
}
export const tools: Record<
  ToolId,
  { title: TextKey; featureId: string; multi: boolean; fields: ToolField[] }
> = {
  convert: {
    title: 'convert',
    featureId: 'F-PRE-01',
    multi: true,
    fields: [
      {
        key: 'output_directory',
        label: 'outputDirectory',
        type: 'directory',
        default: '',
        required: true,
      },
      {
        key: 'format',
        label: 'format',
        type: 'select',
        default: 'COG',
        options: ['GeoTIFF', 'COG', 'ERDAS IMG', 'ENVI', 'PNG', 'JPEG'].map((value) => ({
          value,
          label: value as TextKey,
        })),
      },
      { key: 'add_to_observation', label: 'addToObservation', type: 'boolean', default: false },
    ],
  },
  standardize: {
    title: 'standardize',
    featureId: 'F-PRE-02',
    multi: true,
    fields: [
      crs,
      resolution,
      resampling,
      {
        key: 'dtype',
        label: 'dataType',
        type: 'select',
        default: 'uint16',
        options: options(['uint8', 'uint16', 'int16', 'uint32', 'float32', 'float64']),
      },
      { key: 'nodata', label: 'nodata', type: 'number', default: 0 },
      {
        key: 'name_template',
        label: 'nameTemplate',
        type: 'text',
        default: '{name}',
        required: true,
      },
    ],
  },
  mosaic: {
    title: 'mosaic',
    featureId: 'F-PRE-03',
    multi: true,
    fields: [
      {
        key: 'resolution_mode',
        label: 'resolutionMode',
        type: 'select',
        default: 'first',
        options: options(['highest', 'lowest', 'first', 'custom']),
      },
      resolution,
      resampling,
      {
        key: 'overlap',
        label: 'overlapMethod',
        type: 'select',
        default: 'first',
        options: options(['first', 'last', 'min', 'max']),
      },
    ],
  },
  plot_split: {
    title: 'plotSplit',
    featureId: 'F-PRE-04',
    multi: false,
    fields: [{ key: 'buffer_m', label: 'bufferM', type: 'number', default: 0 }, mask],
  },
  clip: { title: 'clip', featureId: 'F-GIS-01', multi: true, fields: [mask] },
  reproject: { title: 'reproject', featureId: 'F-GIS-02', multi: true, fields: [crs, resampling] },
  resample: {
    title: 'resample',
    featureId: 'F-GIS-03',
    multi: true,
    fields: [resolution, resampling],
  },
  stack: { title: 'stack', featureId: 'F-GIS-04', multi: true, fields: [resampling] },
}
export function defaults(id: ToolId): Record<string, string | number | boolean> {
  return Object.fromEntries(tools[id].fields.map((field) => [field.key, field.default]))
}
export function validFields(id: ToolId, values: Record<string, unknown>) {
  return tools[id].fields.every((field) => {
    const value = values[field.key]
    if (field.required && (value === '' || value == null)) return false
    if (field.type === 'number')
      return (
        typeof value === 'number' &&
        Number.isFinite(value) &&
        (field.min === undefined || value >= field.min)
      )
    if (field.type === 'select') return field.options?.some((option) => option.value === value)
    return true
  })
}
