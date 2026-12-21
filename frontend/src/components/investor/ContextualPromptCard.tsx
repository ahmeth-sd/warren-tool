import { useState } from "react";
import {
  investorErrorMessage,
  useDismissPrompt,
  useSnoozePrompt,
  type ContextualPrompt,
} from "../../api/investor";

interface ContextualPromptCardProps {
  prompt: ContextualPrompt;
}

export function ContextualPromptCard({ prompt }: ContextualPromptCardProps) {
  const snoozeMutation = useSnoozePrompt();
  const dismissMutation = useDismissPrompt();
  const [error, setError] = useState<string | null>(null);
  const busy = snoozeMutation.isPending || dismissMutation.isPending;

  const handleSnooze = async () => {
    setError(null);
    try {
      await snoozeMutation.mutateAsync({
        prompt_type: prompt.prompt_type,
        target_key: prompt.target_key,
        condition_fingerprint: prompt.condition_fingerprint,
      });
    } catch (caught) {
      setError(investorErrorMessage(caught));
    }
  };

  const handleDismiss = async () => {
    setError(null);
    try {
      await dismissMutation.mutateAsync({
        prompt_type: prompt.prompt_type,
        target_key: prompt.target_key,
        condition_fingerprint: prompt.condition_fingerprint,
      });
    } catch (caught) {
      setError(investorErrorMessage(caught));
    }
  };

  return (
    <section
      aria-label="Bağlamsal soru"
      data-testid="contextual-prompt-card"
      className="rounded-xl border border-sky-200 bg-sky-50 p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <p className="text-xs font-semibold uppercase tracking-wide text-sky-700">
            Bağlamsal soru
          </p>
          <h3 className="mt-1 text-base font-semibold text-slate-900">{prompt.title}</h3>
          <p className="mt-1 text-sm text-slate-700">{prompt.message}</p>
          {prompt.decision ? (
            <div className="mt-2 rounded-md border border-sky-200 bg-white/70 px-3 py-2 text-xs text-slate-700">
              <p className="font-medium text-slate-800">{prompt.decision.target_label}</p>
              <p className="mt-0.5">Gerekçe: {prompt.decision.thesis}</p>
              {prompt.decision.review_date ? (
                <p className="mt-0.5">Gözden geçirme tarihi: {prompt.decision.review_date}</p>
              ) : null}
            </div>
          ) : (
            <p className="mt-2 text-xs text-slate-600">Hedef: {prompt.target_label}</p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void handleSnooze()}
            disabled={busy}
            className="rounded-md border border-sky-300 bg-white px-3 py-1.5 text-sm font-medium text-sky-800 hover:bg-sky-100 disabled:opacity-60"
          >
            Şimdi değil
          </button>
          <button
            type="button"
            onClick={() => void handleDismiss()}
            disabled={busy}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-60"
          >
            Gerek yok
          </button>
        </div>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        "Şimdi değil" bu soruyu 7 gün erteler; "Gerek yok" ilgili koşul değişene kadar
        gizler.
      </p>
      {error ? (
        <p role="alert" className="mt-2 text-xs text-red-700">
          {error}
        </p>
      ) : null}
    </section>
  );
}
