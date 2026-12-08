import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";

interface Resource<T> {
  data: T | undefined;
  /** Message to show inline when the last load failed. */
  error: string | null;
  /** Raw error thrown by the last failed fetch (e.g. NotFoundError). */
  errorCause: unknown;
  reload: () => void;
  /** Local update between reloads (e.g. a status pushed by a live event). */
  setData: Dispatch<SetStateAction<T | undefined>>;
}

/**
 * Loads `fetcher` on mount and whenever it or `reload` changes. `fetcher` must be stable
 * (useCallback). `describeError` turns a failure into inline text (and handles 401s).
 */
export function useResource<T>(
  fetcher: () => Promise<T>,
  describeError: (error: unknown) => string,
  onLoad?: (result: T) => void,
): Resource<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string | null>(null);
  const [errorCause, setErrorCause] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const onLoadRef = useRef(onLoad);
  useEffect(() => {
    onLoadRef.current = onLoad;
  }, [onLoad]);

  useEffect(() => {
    let current = true;
    fetcher().then(
      (result) => {
        if (!current) return;
        setData(result);
        setError(null);
        setErrorCause(null);
        onLoadRef.current?.(result);
      },
      (failure) => {
        if (!current) return;
        setErrorCause(failure);
        setError(describeError(failure));
      },
    );
    return () => {
      current = false;
    };
  }, [fetcher, describeError, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  return { data, error, errorCause, reload, setData };
}
