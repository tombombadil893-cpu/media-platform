import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  ArrowRight,
  Check,
  Film,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useHousehold } from "@/lib/context";
import { label, type Title } from "@/lib/api";

export function Heading({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children?: ReactNode;
}) {
  return (
    <header className="page-heading">
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {children}
    </header>
  );
}
export function Empty({
  title = "Nothing here yet",
  children,
  action,
}: {
  title?: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <Film size={28} />
      <h3>{title}</h3>
      <p>{children}</p>
      {action}
    </div>
  );
}
export function Loading() {
  return (
    <div className="stack" aria-label="Loading" role="status">
      <Skeleton className="h-8 w-48" />
      <Skeleton className="h-40 w-full" />
      <Skeleton className="h-24 w-full" />
    </div>
  );
}
export function Failure({
  error,
  retry,
}: {
  error: Error | null;
  retry?: () => void;
}) {
  return (
    <div role="alert" className="callout bad">
      <AlertCircle size={20} />
      <div>
        <strong>Couldn’t load this view</strong>
        <p>{error?.message ?? "Please try again."}</p>
        {retry && (
          <Button variant="outline" onClick={retry}>
            <RefreshCw />
            Try again
          </Button>
        )}
      </div>
    </div>
  );
}
export function Load({
  query,
  children,
}: {
  query: {
    loading: boolean;
    error: Error | null;
    data: any;
    refresh: () => void;
  };
  children: (data: any) => ReactNode;
}) {
  return query.loading ? (
    <Loading />
  ) : query.error ? (
    <Failure error={query.error} retry={query.refresh} />
  ) : query.data ? (
    children(query.data)
  ) : null;
}
export function Status({ value }: { value: string }) {
  return (
    <Badge
      variant="outline"
      className={
        ["completed", "healthy", "ready", "active", "downloaded"].includes(
          value,
        )
          ? "status-good"
          : ["failed", "corrupt", "unsafe"].includes(value)
            ? "status-bad"
            : ""
      }
    >
      {label(value)}
    </Badge>
  );
}
export function Poster({
  title,
  wide = false,
}: {
  title: { name: string; kind?: string; poster_url?: string | null };
  wide?: boolean;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  const source = title.poster_url;
  if (source?.startsWith("/api/v1/web/profiles/") && source !== failed) {
    return (
      <img
        className="poster-image"
        src={source}
        alt=""
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => setFailed(source)}
      />
    );
  }
  return (
    <div
      className={"poster-fallback " + (wide ? "wide" : "")}
      aria-hidden="true"
    >
      <div className="poster-orbit" />
      <span className="poster-type">{title.kind ?? "Media"}</span>
      <strong>{title.name}</strong>
      <Film size={28} />
    </div>
  );
}
export function TitleCard({ title }: { title: Title }) {
  return (
    <Link
      to={
        title.group_path ??
        (title.source_release_id
          ? "/sources/" + title.source_release_id
          : "/titles/" + title.id)
      }
      className="title-card"
    >
      <div className="poster">
        <Poster title={title} />
        <div className="poster-badges">
          {title.downloaded > 0 && (
            <Badge className="status-good">Downloaded</Badge>
          )}
          {title.watched && (
            <Badge className="status-watched">
              <Check size={12} />
              Watched
            </Badge>
          )}
        </div>
      </div>
      <h3>{title.name}</h3>
      <p>
        {title.year ?? "Year unavailable"} · {label(title.format)}
        {title.downloaded > 0 ? ` · ${title.downloaded} local` : ""}
        {(title.seasons ?? 0) > 1 ? ` · ${title.seasons} seasons` : ""}
      </p>
      {title.providers?.length ? (
        <small className="muted">{title.providers.join(" · ")}</small>
      ) : null}
    </Link>
  );
}
export function TitleGrid({ items }: { items: Title[] }) {
  return items.length ? (
    <div className="title-grid">
      {items.map((item) => (
        <TitleCard key={item.id} title={item} />
      ))}
    </div>
  ) : (
    <Empty title="No titles in this selection">
      Search another title or clear your filters.
    </Empty>
  );
}
export function Section({
  title,
  to,
  children,
}: {
  title: string;
  to?: string;
  children: ReactNode;
}) {
  return (
    <section className="section">
      <div className="section-head">
        <h2>{title}</h2>
        {to && (
          <Link to={to}>
            View all <ArrowRight size={14} />
          </Link>
        )}
      </div>
      {children}
    </section>
  );
}
export function Action({
  children,
  action,
  variant = "outline",
  disabled = false,
}: {
  children: ReactNode;
  action: () => Promise<unknown>;
  variant?: "default" | "outline" | "destructive" | "ghost";
  disabled?: boolean;
}) {
  const { notice } = useHousehold();
  const [busy, setBusy] = useState(false);
  return (
    <Button
      variant={variant}
      disabled={busy || disabled}
      onClick={async () => {
        setBusy(true);
        try {
          await action();
        } catch (e) {
          notice((e as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      {busy && <Loader2 className="animate-spin" />}
      {children}
    </Button>
  );
}
export function Confirm({
  open,
  setOpen,
  title,
  description,
  children,
  action,
  button = "Confirm",
}: {
  open: boolean;
  setOpen: (open: boolean) => void;
  title: string;
  description: string;
  children?: ReactNode;
  action: () => Promise<unknown>;
  button?: string;
}) {
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {children}
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Back
          </Button>
          <Action
            action={async () => {
              // Multi-step reviews can keep the dialog open for the final confirmation.
              if ((await action()) !== false) setOpen(false);
            }}
          >
            {button}
          </Action>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
export function Facts({ data }: { data: Record<string, unknown> }) {
  return (
    <dl className="facts">
      {Object.entries(data)
        .filter(([, value]) => value !== undefined)
        .map(([key, value]) => (
          <div key={key}>
            <dt>{label(key)}</dt>
            <dd>
              {typeof value === "boolean"
                ? value
                  ? "Yes"
                  : "No"
                : label(value)}
            </dd>
          </div>
        ))}
    </dl>
  );
}
