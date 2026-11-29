import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Load } from "@/components/common";
import { api, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";

// Explicit UI preset, reviewed against Google's model/pricing docs on 2026-11-30.
// Nothing is persisted or enabled until the administrator saves the form.
const GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta";
const GOOGLE_MODEL = "gemini-3.5-flash-lite";
const googleCompleteEndpoint = (value: string | null) =>
  /^https:\/\/generativelanguage\.googleapis\.com\/v1beta\/models\/[A-Za-z0-9_.-]{1,100}:generateContent$/.test(
    value ?? "",
  );
const normalizedEndpoint = (value: string | null) =>
  value?.trim().replace(/\/+$/, "") || null;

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

function prepared(initial: Connection): Connection {
  const endpoint = normalizedEndpoint(initial.base_url);
  // Preserve existing custom connections/models, including incomplete custom setups.
  if (
    (!endpoint && (!initial.model || initial.model === GOOGLE_MODEL)) ||
    endpoint === GOOGLE_URL ||
    googleCompleteEndpoint(endpoint)
  ) {
    const model =
      !initial.model || initial.model === "auto" ? GOOGLE_MODEL : initial.model;
    return {
      ...initial,
      base_url: GOOGLE_URL,
      model,
      free_project_confirmed:
        endpoint === GOOGLE_URL && initial.model === model
          ? initial.free_project_confirmed
          : false,
    };
  }
  return initial;
}

export function GeminiSettings({ onSaved }: { onSaved: () => void }) {
  const query = useQuery<Connection>("/integrations/gemini/settings");
  return (
    <section className="panel space-top">
      <h2>Set up Gemini</h2>
      <p>
        Paste your Google AI Studio API key. We fill in the API address and
        recommended model for you.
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
  const [form, setForm] = useState(() => prepared(initial));
  const [key, setKey] = useState("");
  const [remove, setRemove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { notice } = useHousehold();
  const patch = (value: Partial<Connection>) =>
    setForm((previous) => ({ ...previous, ...value }));
  const recommended =
    normalizedEndpoint(form.base_url) === GOOGLE_URL &&
    form.model === GOOGLE_MODEL;
  const needsReplacement =
    initial.has_key &&
    !remove &&
    !key.trim() &&
    normalizedEndpoint(initial.base_url) !==
      normalizedEndpoint(form.base_url) &&
    !(
      googleCompleteEndpoint(normalizedEndpoint(initial.base_url)) &&
      normalizedEndpoint(form.base_url) === GOOGLE_URL
    );
  const hasKey = !remove && (!!key.trim() || initial.has_key);
  const activationHint = remove
    ? "Save below to remove the key and disable Gemini."
    : needsReplacement
      ? "Paste your API key again to use this API address. The saved key stays protected."
      : !hasKey
        ? "Add your API key to enable Gemini."
        : !form.base_url?.trim() || !form.model?.trim()
          ? "Complete the connection in Advanced settings, or use the recommended Google settings."
          : !form.free_project_confirmed
            ? "Confirm that your Google project has billing disabled to enable Gemini."
            : "Ready to save and enable. Saving sends no test request to Google.";
  const canEnable =
    hasKey &&
    !needsReplacement &&
    !!form.base_url?.trim() &&
    !!form.model?.trim() &&
    form.free_project_confirmed;

  async function save(enabled: boolean) {
    setBusy(true);
    setError("");
    try {
      await api("/integrations/gemini/settings", "PUT", {
        revision: form.revision,
        enabled,
        search_grouping: form.search_grouping,
        free_project_confirmed: form.free_project_confirmed,
        base_url: form.base_url?.trim() || null,
        model: form.model?.trim() || null,
        requests_per_day: form.requests_per_day,
        requests_per_hour: form.requests_per_hour,
        min_interval_seconds: form.min_interval_seconds,
        max_output_tokens: form.max_output_tokens,
        timeout_seconds: form.timeout_seconds,
        ...(key.trim() ? { api_key: key.trim() } : {}),
        remove_key: remove,
      });
      setKey("");
      notice(
        enabled
          ? "Gemini enabled. No test request was sent."
          : "Settings saved. Gemini is disabled.",
      );
      onSaved();
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : "Could not save settings.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="stack space-top"
      onSubmit={(event) => {
        event.preventDefault();
        if (canEnable && !busy) void save(true);
      }}
    >
      <fieldset disabled={busy} className="stack">
        <div className="callout">
          <div>
            <strong>
              {recommended
                ? "Google AI Studio · Recommended setup"
                : "Your saved or custom connection"}
            </strong>
            <p>
              {recommended
                ? "Gemini 3.5 Flash-Lite is selected. You do not need to enter a URL or model name."
                : "Your connection is preserved. You can use the recommended Google setup or review your connection in Advanced settings."}
            </p>
            <small>
              {initial.enabled ? "Currently enabled" : "Currently disabled"} ·
              Changes apply when you save.
            </small>
            {!recommended && (
              <Button
                type="button"
                variant="outline"
                onClick={() =>
                  patch({
                    base_url: GOOGLE_URL,
                    model: GOOGLE_MODEL,
                    free_project_confirmed: false,
                  })
                }
              >
                Use recommended Google settings
              </Button>
            )}
          </div>
        </div>
        <div className="stack">
          <Label htmlFor="gemini-key">
            {initial.has_key
              ? "API key (already saved)"
              : "Google AI Studio API key"}
          </Label>
          <Input
            id="gemini-key"
            type="password"
            autoComplete="new-password"
            spellCheck={false}
            maxLength={200}
            value={key}
            disabled={remove}
            onChange={(event) => {
              setKey(event.target.value);
              patch({ free_project_confirmed: false });
            }}
            placeholder={
              needsReplacement
                ? "Paste your key again for this API address"
                : initial.has_key
                  ? "Leave blank to keep your saved key"
                  : "Paste your API key"
            }
          />
          <small>
            Stored privately on your server.{" "}
            <a
              href="https://aistudio.google.com/api-keys"
              target="_blank"
              rel="noreferrer"
            >
              Find your key in Google AI Studio ↗
            </a>
          </small>
        </div>
        <div className="callout">
          <div>
            <strong>Keep it on the free tier</strong>
            <p>
              Use a Google project with billing disabled. This app cannot check
              or change your Google billing settings.
            </p>
            <label className="check-row">
              <Checkbox
                checked={form.free_project_confirmed}
                onCheckedChange={(value) =>
                  patch({ free_project_confirmed: value === true })
                }
              />
              My key's Google project has billing disabled, and I am using a
              model with a free tier.
            </label>
            <small>
              <a
                href="https://aistudio.google.com/docs/billing"
                target="_blank"
                rel="noreferrer"
              >
                Check Google billing guidance ↗
              </a>
            </small>
          </div>
        </div>
        <label className="check-row">
          <Checkbox
            checked={form.search_grouping}
            onCheckedChange={(value) =>
              patch({ search_grouping: value === true })
            }
          />
          Use Gemini to group anime search results
        </label>
        <small>
          This optional feature sends public provider titles and season labels
          to the selected API. Ordinary title matching stays available when
          Gemini is off or at its limit.
        </small>
        <details
          open={
            !normalizedEndpoint(initial.base_url) &&
            !!initial.model &&
            initial.model !== GOOGLE_MODEL
              ? true
              : undefined
          }
        >
          <summary>Advanced settings</summary>
          <div className="stack space-top">
            <p>
              The recommended setup works with a Google AI Studio key. Only
              change these fields for a different model or a Gemini-compatible
              service.
            </p>
            <div className="two-col">
              <div className="stack">
                <Label htmlFor="gemini-endpoint">API base URL</Label>
                <Input
                  id="gemini-endpoint"
                  type="url"
                  value={form.base_url ?? ""}
                  onChange={(event) =>
                    patch({
                      base_url: event.target.value,
                      free_project_confirmed: false,
                    })
                  }
                />
                <small>
                  The base address only, without /models or :generateContent.
                  Switching services requires re-entering your key.
                </small>
              </div>
              <div className="stack">
                <Label htmlFor="gemini-model">Model name</Label>
                <Input
                  id="gemini-model"
                  value={form.model ?? ""}
                  onChange={(event) =>
                    patch({
                      model: event.target.value,
                      free_project_confirmed: false,
                    })
                  }
                />
                <small>
                  The recommended model is <code>{GOOGLE_MODEL}</code>.{" "}
                  <a
                    href="https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite"
                    target="_blank"
                    rel="noreferrer"
                  >
                    Google's model pricing ↗
                  </a>
                </small>
              </div>
            </div>
            <h3>Request limits</h3>
            <p>
              These limits cap usage. They do not prevent charges if Google
              billing is enabled.
            </p>
            <div className="two-col">
              {(
                [
                  ["requests_per_day", "Requests per day", 1, 1000],
                  ["requests_per_hour", "Requests per hour", 1, 200],
                  [
                    "min_interval_seconds",
                    "Minimum interval (seconds)",
                    1,
                    3600,
                  ],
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
                    onChange={(event) =>
                      patch({ [name]: Number(event.target.value) })
                    }
                  />
                </div>
              ))}
            </div>
            {initial.has_key && (
              <label className="check-row">
                <Checkbox
                  checked={remove}
                  onCheckedChange={(value) => {
                    setRemove(value === true);
                    setKey("");
                    patch({ free_project_confirmed: false });
                  }}
                />
                Remove the saved key and disable Gemini
              </label>
            )}
          </div>
        </details>
      </fieldset>
      {error && (
        <p role="alert" className="callout bad">
          {error}
        </p>
      )}
      <p id="gemini-enable-help" role="status" className="muted small">
        {activationHint}
      </p>
      <div className="row wrap">
        <Button
          type="submit"
          disabled={busy || !canEnable}
          aria-describedby="gemini-enable-help"
        >
          {busy
            ? "Saving…"
            : initial.enabled
              ? "Save changes"
              : "Save & enable Gemini"}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={busy || needsReplacement}
          onClick={() => void save(false)}
        >
          {remove
            ? "Remove key & disable"
            : initial.enabled
              ? "Save & disable Gemini"
              : "Save without enabling"}
        </Button>
      </div>
    </form>
  );
}
