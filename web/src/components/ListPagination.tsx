"use client";

export type PageSize = 10 | 50 | 100;

export const PAGE_SIZE_OPTIONS: PageSize[] = [10, 50, 100];

type ListPaginationProps = {
  page: number;
  pageSize: PageSize;
  total: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: PageSize) => void;
};

export function totalPages(total: number, pageSize: number) {
  return Math.max(1, Math.ceil(total / pageSize));
}

export default function ListPagination({
  page,
  pageSize,
  total,
  onPageChange,
  onPageSizeChange,
}: ListPaginationProps) {
  const pages = totalPages(total, pageSize);
  const start = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, total);

  return (
    <div className="flex flex-col gap-3 border-t border-bn-border px-3 py-3 text-sm sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:px-4">
      <div className="text-xs text-bn-muted">
        {total === 0 ? "暂无数据" : `第 ${start}-${end} 条，共 ${total} 条`}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 sm:justify-end">
        <div className="flex items-center gap-2 text-xs text-bn-muted">
          <span>每页</span>
          {PAGE_SIZE_OPTIONS.map((size) => (
            <button
              key={size}
              type="button"
              onClick={() => onPageSizeChange(size)}
              className={`min-h-9 min-w-9 rounded px-2.5 py-1.5 ${
                pageSize === size ? "bg-bn-yellow text-bn-bg" : "bg-bn-panel hover:text-bn-text"
              }`}
            >
              {size}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
            className="min-h-9 rounded bg-bn-panel px-3 py-1.5 text-xs disabled:opacity-40"
          >
            上一页
          </button>
          <span className="font-mono text-xs text-bn-muted">
            {page} / {pages}
          </span>
          <button
            type="button"
            disabled={page >= pages}
            onClick={() => onPageChange(page + 1)}
            className="min-h-9 rounded bg-bn-panel px-3 py-1.5 text-xs disabled:opacity-40"
          >
            下一页
          </button>
        </div>
      </div>
    </div>
  );
}

export type Paginated<T> = {
  items: T[];
  total: number;
};
