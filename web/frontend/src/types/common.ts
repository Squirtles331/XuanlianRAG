export interface Page<T> { items: T[]; nextCursor: string | null }
export interface Result<T> { data: T; traceId: string }
