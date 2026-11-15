// SPDX-License-Identifier: AGPL-3.0-only
import type { Collection } from '../stores/workbench'
export function withoutNullIds(collection: Collection) {
  return {
    ...collection,
    features: collection.features.map((feature) => {
      const result = { ...feature }
      if (result.id == null) delete result.id
      return result
    }),
  }
}
