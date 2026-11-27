import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Load } from "@/components/common";
import { api, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";

interface Connection {
  revision: string;
  enabled: boolean;
  search_grouping: boolean;
  free_project_confirmed: boolean;
  base_url: string | null;
  model: string | null;
  has_key: boolean;
  requests_per_day: number;
  requests_per_hour: number;
  min_interval_seconds: number;
  max_output_tokens: number;
  timeout_seconds: number;
}

export function GeminiSettings({ onSaved }: { onSaved: () => void }) {
  const query = useQuery<Connection>("/integrations/gemini/settings");
  return (
    <section className="panel space-top">
      <h2>Gemini connection</h2>
      <p>
        Group matching anime across providers. Title matching keeps search
        available when Gemini is off, unavailable or at its limit.
      </p>
      <Load query={query}>
        {(data: Connection) => (
          <ConnectionForm
            key={data.revision}
            initial={data}
            onSaved={() => {
              query.refresh();
              onSaved();
            }}
          />
        )}
      </Load>
    </section>
  );
}

function ConnectionForm({
  initial,
  onSaved,
}: {
  initial: Connection;
  onSaved: () => void;
}) {
  const [form, setForm] = useState(initial);
  const [key, setKey] = useState("");
  const [remove, setRemove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { notice } = useHousehold();
  const patch = (value: Partial<Connection>) =>
    setForm((previous) => ({ ...previous, ...value }));
  return (
    <form
      className="stack space-top"
      onSubmit={async (event) => {
        event.preventDefault();
        setBusy(true);
        setError("");
        try {
          const fields = form;
          await api("/integrations/gemini/settings", "PUT", {
            revision: fields.revision,
            enabled: fields.enabled,
            search_grouping: fields.search_grouping,
            free_project_confirmed: fields.free_project_confirmed,
            base_url: fields.base_url?.trim() || null,
            model: fields.model?.trim() || null,
            requests_per_day: fields.requests_per_day,
            requests_per_hour: fields.requests_per_hour,
            min_interval_seconds: fields.min_interval_seconds,
            max_output_tokens: fields.max_output_tokens,
            timeout_seconds: fields.timeout_seconds,
            ...(key ? { api_key: key.trim() } : {}),
            remove_key: remove,
          });
          setKey("");
          notice("Gemini settings saved. No test request was sent.");
          onSaved();
        } catch (failure) {
          setError(
            failure instanceof Error
              ? failure.message
              : "Could not save settings.",
          );
        } finally {
          setBusy(false);
        }
      }}
    >
      <fieldset disabled={busy} className="stack">
        <div className="two-col">
          <div className="stack">
            <Label htmlFor="gemini-endpoint">API base URL</Label>
            <Input
              id="gemini-endpoint"
              type="url"
              value={form.base_url ?? ""}
              onChange={(e) =>
                patch({
                  base_url: e.target.value,
                  free_project_confirmed: false,
                })
              }
              placeholder="Enter your Gemini API base URL"
            />
            <small>
              Use a Gemini generateContent endpoint. Changing it requires a
              replacement key.
            </small>
          </div>
          <div className="stack">
            <Label htmlFor="gemini-model">Model</Label>
            <Input
              id="gemini-model"
              value={form.model ?? ""}
              onChange={(e) =>
                patch({ model: e.target.value, free_project_confirmed: false })
              }
              placeholder="Enter a model with a free tier"
            />
            <small>
              Check that this model is available on your free-tier project.
            </small>
          </div>
        </div>
        <div className="stack">
          <Label htmlFor="gemini-key">
            {initial.has_key ? "Replace API key" : "API key"}
          </Label>
          <Input
            id="gemini-key"
            type="password"
            autoComplete="new-password"
            spellCheck={false}
            value={key}
            disabled={remove}
            onChange={(e) => {
              setKey(e.target.value);
              patch({ free_project_confirmed: false });
            }}
            placeholder={
              initial.has_key
                ? "Key saved — leave blank to keep it"
                : "Paste your API key"
            }
          />
          <small>
            Stored privately on your server. The saved key is never displayed
            here.
          </small>
        </div>
        {initial.has_key && (
          <label className="check-row">
            <Checkbox
              checked={remove}
              onCheckedChange={(value) => {
                setRemove(value === true);
                setKey("");
                patch({ enabled: false, free_project_confirmed: false });
              }}
            />
            Remove the saved key
          </label>
        )}
        <div className="callout">
          <div>
            <strong>Free-tier requirement</strong>
            <p>
              This app cannot switch off or verify Google Cloud billing. Disable
              billing for this key’s project in Google Cloud, then confirm
              below. Request limits cap usage; they do not prevent charges on a
              billed project.
            </p>
            <label className="check-row">
              <Checkbox
                checked={form.free_project_confirmed}
                onCheckedChange={(value) =>
                  patch({ free_project_confirmed: value === true })
                }
              />
              I confirm this key belongs to a project with billing disabled and
              the selected model has a free tier.
            </label>
          </div>
        </div>
        <label className="check-row">
          <Checkbox
            checked={form.enabled}
            onCheckedChange={(value) => patch({ enabled: value === true })}
          />
          Enable Gemini
        </label>
        <label className="check-row">
          <Checkbox
            checked={form.search_grouping}
            onCheckedChange={(value) =>
              patch({ search_grouping: value === true })
            }
          />
          Use Gemini to group anime search results
        </label>
        <p>
          When enabled, grouping sends provider titles and season labels to the
          configured API. Downloads still require your review.
        </p>
        <details>
          <summary>Request limits</summary>
          <div className="two-col space-top">
            {(
              [
                ["requests_per_day", "Requests per day", 1, 1000],
                ["requests_per_hour", "Requests per hour", 1, 200],
                ["min_interval_seconds", "Minimum interval (seconds)", 1, 3600],
                ["max_output_tokens", "Maximum output tokens", 128, 2048],
                ["timeout_seconds", "Timeout (seconds)", 2, 60],
              ] as const
            ).map(([name, text, min, max]) => (
              <div className="stack" key={name}>
                <Label htmlFor={"gemini-" + name}>{text}</Label>
                <Input
                  id={"gemini-" + name}
                  type="number"
                  min={min}
                  max={max}
                  required
                  value={form[name]}
                  onChange={(e) => patch({ [name]: Number(e.target.value) })}
                />
              </div>
            ))}
          </div>
        </details>
      </fieldset>
      {error && (
        <p role="alert" className="callout bad">
          {error}
        </p>
      )}
      <div>
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save Gemini settings"}
        </Button>
      </div>
    </form>
  );
}
