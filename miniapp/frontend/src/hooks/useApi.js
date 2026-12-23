// Screens read through the one cache (data/store.js): what was shown once stays on screen while it is fetched again.
import { useCallback, useEffect } from 'react'
import { load, useData } from '../data/store.js'

export function useApi(path, deps = []) {
  const { data, error, pending } = useData(path, false)
  useEffect(() => {
    if (path) load(path)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps])
  const refetch = useCallback(() => path && load(path), [path])
  return { data, loading: !!path && !data && (pending || !error), error: data ? null : error, refetch }
}
