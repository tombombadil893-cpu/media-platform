import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Check, Film, LoaderCircle, Star } from "lucide-react";
import { AnimeGroup } from "@/pages/anime-group";
import { Action, Load } from "@/components/common";
import { Button } from "@/components/ui/button";
import { api, date, label, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";

const states: Record<string, string> = {
  checking: "Checking sources…",
  busy: "Waiting to check",
  unavailable: "Temporarily unavailable",
  no_match: "No matching release found",
  matched: "Release found · checking episodes",
  availability_unavailable: "Release found · episode check unavailable",
  ready: "Available",
  listed: "Release listed · no episodes yet",
};

export function AnimeDiscoveryPage() {
  const { discoveryId } = useParams();
  return <DiscoveryDetails key={discoveryId} />;
}

function DiscoveryDetails() {
  const { discoveryId } = useParams();
  const { profile, notice } = useHousehold();
  const path = "/web/profiles/" + profile!.id + "/anime-discovery";
  const details = useQuery(path + "/" + discoveryId, 2000);
  const data = details.data;
  const providers = data?.providers_status || [];
  const [chosen, setChosen] = useState("");
  const editions = providers.flatMap((p: any) => p.editions);
  const preferred = providers.find(
    (p: any) => p.provider === data?.preferred_provider,
  );
  const automatic = (
    preferred?.editions.length === 1 &&
    !preferred.editions[0].edition_review_required
      ? preferred
      : providers.find(
          (p: any) =>
            p.editions.length === 1 && !p.editions[0].edition_review_required,
        )
  )?.editions[0];
  const automaticKey = automatic
    ? automatic.provider + ":" + automatic.source_id
    : "";
  // Retain the first network result before committing the selection UI; later
  // provider responses must not replace an open download review.
  if (!chosen && automaticKey) setChosen(automaticKey);
  const selected =
    editions.find((e: any) => e.provider + ":" + e.source_id === chosen) ||
    (!chosen ? automatic : null);
  const selection = useQuery(
    selected
      ? path +
          "/" +
          discoveryId +
          "/selection?" +
          new URLSearchParams({
            provider: selected.provider,
            source_id: selected.source_id,
          })
      : null,
  );
  const panel = (
    <div className="discovery-providers" aria-label="Download providers">
      <div className="section-head">
        <p className="muted">
          Sources update independently. Choose your preferred release.
        </p>
        {selected && data?.preferred_provider !== selected.provider && (
          <Action
            variant="ghost"
            action={async () => {
              await api(path + "/preference", "PUT", {
                provider: selected.provider,
              });
              notice("Preferred provider saved for this profile.");
              details.refresh();
            }}
          >
            <Star size={14} /> Prefer{" "}
            {
              providers.find((p: any) => p.provider === selected.provider)
                ?.label
            }
          </Action>
        )}
      </div>
      {providers.map((p: any) => (
        <div
          key={p.provider}
          className={
            "discovery-provider " +
            (selected?.provider === p.provider ? "selected" : "")
          }
        >
          <div>
            <strong>{p.label}</strong>
            {data?.preferred_provider === p.provider && (
              <small className="muted"> · Preferred</small>
            )}
            <p className="muted">
              {p.checking && <LoaderCircle className="spin" size={13} />}{" "}
              {states[p.state] || label(p.state)}
              {p.episodes !== undefined &&
                " · " + p.episodes + (p.truncated ? "+" : "") + " episodes"}
              {p.voice_attested && " · Russian DUB (publisher)"}
            </p>
            <small className="muted">
              {p.checked_at
                ? "Checked " + date(p.checked_at)
                : "No availability check yet"}{" "}
              ·{" "}
              {p.qualities?.length
                ? p.qualities.join(", ") + " reported"
                : "Quality not reported"}
            </small>
          </div>
          <div className="row wrap">
            {p.editions.map((e: any) => (
              <Button
                key={e.source_id}
                variant={
                  selected?.provider === e.provider &&
                  selected?.source_id === e.source_id
                    ? "secondary"
                    : "outline"
                }
                aria-pressed={
                  selected?.provider === e.provider &&
                  selected?.source_id === e.source_id
                }
                onClick={() => setChosen(e.provider + ":" + e.source_id)}
              >
                {selected?.provider === e.provider &&
                  selected?.source_id === e.source_id && <Check size={14} />}
                {p.editions.length > 1 ? e.titles[0] : "Use " + p.label}
                {e.edition_review_required && " · Check edition (year unknown)"}
              </Button>
            ))}
          </div>
        </div>
      ))}
      {!providers.length && (
        <p className="callout">
          No download providers are configured.{" "}
          <Link to="/admin/providers">Open Providers</Link>
        </p>
      )}
    </div>
  );
  return (
    <Load query={details}>
      {() => (
        <>
          {selection.data ? (
            <AnimeGroup
              key={selection.data.snapshot}
              sourceSnapshot={selection.data.snapshot}
              catalogue={data}
              providerPanel={panel}
            />
          ) : (
            <>
              <nav className="breadcrumbs">
                <Link to="/anime">Anime</Link>
                <span> / {data.name}</span>
              </nav>
              <section className="anime-hero">
                {data.poster_url && (
                  <div
                    className="anime-backdrop"
                    style={{
                      backgroundImage: 'url("' + data.poster_url + '")',
                    }}
                    aria-hidden="true"
                  />
                )}
                <div className="anime-cover">
                  {data.poster_url ? (
                    <img src={data.poster_url} alt={data.name + " cover"} />
                  ) : (
                    <Film size={52} />
                  )}
                </div>
                <div className="anime-summary">
                  <span className="eyebrow">
                    ANIME · {data.metadata.year || "Year unavailable"}
                  </span>
                  <h1>{data.name}</h1>
                  <p className="muted">
                    {data.metadata.aliases
                      .filter((a: string) => a !== data.name)
                      .join(" · ")}
                  </p>
                  <p>
                    {label(data.metadata.airing_status)} ·{" "}
                    {data.metadata.total_episodes || "Unknown"} episodes ·{" "}
                    {data.metadata.rating
                      ? data.metadata.rating + " / 10"
                      : "Not rated"}
                  </p>
                  <p className="muted">
                    Choose a source below to download the full series, start
                    from an episode, or watch for new releases.
                  </p>
                </div>
              </section>
              {panel}
              {selection.error && (
                <p className="callout" role="alert">
                  {selection.error.message}
                </p>
              )}
            </>
          )}
          <p className="muted small">
            Title metadata:{" "}
            <a
              href={"https://shikimori.io/animes/" + data.id}
              target="_blank"
              rel="noreferrer"
            >
              Shikimori
            </a>
            . Source availability is checked separately.
          </p>
        </>
      )}
    </Load>
  );
}
