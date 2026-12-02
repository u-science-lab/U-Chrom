import type { MatrixData } from './matrix'

const MATRIX_CACHE_SIZE = 32
const matrixCache = new Map<string, MatrixData>()
const inflight = new Map<string, Promise<MatrixData>>()

export function hasCachedMatrix(key: string): boolean {
  return matrixCache.has(key)
}

export function cachedMatrix(key: string, load: () => Promise<MatrixData>): Promise<MatrixData> {
  const hit = matrixCache.get(key)
  if (hit) {
    matrixCache.delete(key)
    matrixCache.set(key, hit)
    return Promise.resolve(hit)
  }
  let p = inflight.get(key)
  if (!p) {
    p = load()
      .then((m) => {
        matrixCache.set(key, m)
        while (matrixCache.size > MATRIX_CACHE_SIZE) matrixCache.delete(matrixCache.keys().next().value as string)
        return m
      })
      .finally(() => inflight.delete(key))
    inflight.set(key, p)
  }
  return p
}

export function clearMatrixCache(datasetId?: string): void {
  if (!datasetId) {
    matrixCache.clear()
    return
  }
  const prefix = `${datasetId}|`
  for (const k of [...matrixCache.keys()]) {
    if (k.startsWith(prefix)) matrixCache.delete(k)
  }
}
