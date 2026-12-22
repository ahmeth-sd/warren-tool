import { useState } from "react";
import {
  investorErrorMessage,
  useActivePrompt,
  useDecisions,
  useInvestorProfile,
  usePreferences,
  useProfileRevisions,
  useUpdatePreferences,
} from "../../api/investor";
import { ChartStatus } from "../chart/ChartStatus";
import { ContextualPromptCard } from "./ContextualPromptCard";
import { DecisionsPanel } from "./DecisionsPanel";
import { PortfolioReviewPanel } from "./PortfolioReviewPanel";
import { ProfilePanel } from "./ProfilePanel";

export function InvestorPage() {
  const profileQuery = useInvestorProfile();
  const revisionsQuery = useProfileRevisions();
  const decisionsQuery = useDecisions();
  const promptQuery = useActivePrompt();
  const preferencesQuery = usePreferences();
  const preferencesMutation = useUpdatePreferences();
  const [preferenceError, setPreferenceError] = useState<string | null>(null);

  const isLoading =
    profileQuery.isLoading || revisionsQuery.isLoading || decisionsQuery.isLoading;
  const isError =
    profileQuery.isError || revisionsQuery.isError || decisionsQuery.isError;

  const handlePreferencesToggle = async (enabled: boolean) => {
    setPreferenceError(null);
    try {
      await preferencesMutation.mutateAsync(enabled);
    } catch (caught) {
      setPreferenceError(investorErrorMessage(caught));
    }
  };

  return (
    <div className="space-y-6" data-testid="investor-page">
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-xl font-bold tracking-tight text-slate-900">
              Yatırımcı Hafızası
            </h2>
            <p className="mt-1 max-w-3xl text-sm text-slate-600">
              Yatırımcı profiliniz ve istediğiniz karar gerekçeleriniz yerelde, sürümlü ve
              düzenlenebilir biçimde saklanır. Bağlamsal sorular yalnızca bu sayfada, tek
              seferde en fazla bir tane gösterilir ve hiçbir işlem için zorunlu değildir.
            </p>
          </div>
          <label className="flex items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={preferencesQuery.data?.contextual_prompts_enabled ?? true}
              disabled={preferencesQuery.isLoading || preferencesMutation.isPending}
              onChange={(event) => void handlePreferencesToggle(event.target.checked)}
              aria-label="Bağlamsal soruları göster"
            />
            Bağlamsal soruları göster
          </label>
        </div>
        {preferenceError ? (
          <p role="alert" className="mt-2 text-xs text-red-700">
            {preferenceError}
          </p>
        ) : null}
      </section>

      {promptQuery.data ? <ContextualPromptCard prompt={promptQuery.data} /> : null}

      {isLoading ? (
        <ChartStatus variant="loading" title="Yatırımcı profili yükleniyor..." />
      ) : isError ? (
        <ChartStatus
          variant="error"
          title="Yatırımcı verileri alınamadı"
          message={investorErrorMessage(
            profileQuery.error ?? revisionsQuery.error ?? decisionsQuery.error,
          )}
          onRetry={() => {
            void profileQuery.refetch();
            void revisionsQuery.refetch();
            void decisionsQuery.refetch();
          }}
        />
      ) : (
        <>
          <ProfilePanel
            profile={profileQuery.data ?? null}
            revisions={revisionsQuery.data ?? []}
          />
          <DecisionsPanel decisions={decisionsQuery.data ?? []} />
          <PortfolioReviewPanel />
        </>
      )}
    </div>
  );
}
