import { useState, type FormEvent } from "react";
import {
  INVESTMENT_HORIZONS,
  LIQUIDITY_NEEDS,
  RISK_TOLERANCES,
  investorErrorMessage,
  useSaveProfile,
  type InvestmentHorizon,
  type InvestorProfile,
  type LiquidityNeed,
  type ProfileChangeSource,
  type RiskTolerance,
} from "../../api/investor";
import { formatIsoDateTime } from "../chart/timeFormat";
import {
  INVESTMENT_HORIZON_LABELS,
  LIQUIDITY_NEED_LABELS,
  PROFILE_SOURCE_LABELS,
  RISK_TOLERANCE_LABELS,
} from "./investorFormat";

interface ProfilePanelProps {
  profile: InvestorProfile | null;
  revisions: InvestorProfile[];
}

interface ProfileFormState {
  risk_tolerance: RiskTolerance;
  investment_horizon: InvestmentHorizon;
  liquidity_need: LiquidityNeed;
  objectives: string;
  constraints: string;
  change_note: string;
}

function formFromProfile(profile: InvestorProfile | null): ProfileFormState {
  return {
    risk_tolerance: profile?.risk_tolerance ?? "moderate",
    investment_horizon: profile?.investment_horizon ?? "long",
    liquidity_need: profile?.liquidity_need ?? "low",
    objectives: profile?.objectives ?? "",
    constraints: profile?.constraints ?? "",
    change_note: "",
  };
}

export function ProfilePanel({ profile, revisions }: ProfilePanelProps) {
  const saveMutation = useSaveProfile();
  const [mode, setMode] = useState<ProfileChangeSource | null>(null);
  const [form, setForm] = useState<ProfileFormState>(() => formFromProfile(profile));
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const startMode = (nextMode: ProfileChangeSource) => {
    setMode(nextMode);
    setForm(formFromProfile(profile));
    setError(null);
    setFeedback(null);
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (mode === null) {
      return;
    }
    setError(null);
    setFeedback(null);
    try {
      const saved = await saveMutation.mutateAsync({
        risk_tolerance: form.risk_tolerance,
        investment_horizon: form.investment_horizon,
        liquidity_need: form.liquidity_need,
        objectives: form.objectives.trim() || null,
        constraints: form.constraints.trim() || null,
        change_source: mode,
        change_note: form.change_note.trim() || null,
      });
      setFeedback(`Profil güncellendi (sürüm ${saved.version_no}).`);
      setMode(null);
    } catch (caught) {
      setError(investorErrorMessage(caught));
    }
  };

  return (
    <section
      aria-label="Yatırımcı Profili"
      data-testid="profile-panel"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900">Yatırımcı Profili</h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Risk toleransı, yatırım ufku, likidite ihtiyacı, hedefler ve kısıtlar. Her
            güncelleme geçmişi koruyan yeni bir sürüm oluşturur.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => startMode("manual_edit")}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
          >
            Profili Düzenle
          </button>
          <button
            type="button"
            onClick={() => startMode("self_assessment")}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700"
          >
            Kısa Değerlendirmeyle Güncelle
          </button>
        </div>
      </div>

      {feedback ? (
        <p role="status" className="mt-3 text-sm text-emerald-700">
          {feedback}
        </p>
      ) : null}

      {profile ? (
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg bg-slate-50 p-3">
            <p className="text-xs text-slate-500">Risk Toleransı</p>
            <p className="mt-1 text-sm font-medium text-slate-900">
              {RISK_TOLERANCE_LABELS[profile.risk_tolerance] ?? profile.risk_tolerance}
            </p>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <p className="text-xs text-slate-500">Yatırım Ufku</p>
            <p className="mt-1 text-sm font-medium text-slate-900">
              {INVESTMENT_HORIZON_LABELS[profile.investment_horizon] ??
                profile.investment_horizon}
            </p>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <p className="text-xs text-slate-500">Likidite İhtiyacı</p>
            <p className="mt-1 text-sm font-medium text-slate-900">
              {LIQUIDITY_NEED_LABELS[profile.liquidity_need] ?? profile.liquidity_need}
            </p>
          </div>
          <div className="rounded-lg bg-slate-50 p-3 sm:col-span-3">
            <p className="text-xs text-slate-500">Hedefler</p>
            <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800">
              {profile.objectives ?? "Belirtilmedi"}
            </p>
            <p className="mt-3 text-xs text-slate-500">Kısıtlar</p>
            <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800">
              {profile.constraints ?? "Belirtilmedi"}
            </p>
            <p className="mt-3 text-xs text-slate-400">
              Sürüm {profile.version_no} ·{" "}
              {PROFILE_SOURCE_LABELS[profile.change_source] ?? profile.change_source}
              {profile.created_at
                ? ` · ${formatIsoDateTime(profile.created_at) ?? profile.created_at}`
                : ""}
            </p>
          </div>
        </div>
      ) : (
        <p
          data-testid="profile-empty-state"
          className="mt-4 rounded-lg bg-slate-50 px-3 py-3 text-sm text-slate-600"
        >
          Henüz yatırımcı profili kaydedilmedi. Profilinizi düzenleyebilir veya kısa bir
          öz-değerlendirme ile oluşturabilirsiniz.
        </p>
      )}

      {mode !== null ? (
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="mt-4 grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2"
        >
          <h4 className="text-sm font-semibold text-slate-800 sm:col-span-2">
            {mode === "self_assessment"
              ? "Kısa öz-değerlendirme (5 soru)"
              : "Profili düzenle"}
          </h4>
          <div>
            <label htmlFor="profile-risk" className="block text-xs font-medium text-slate-600">
              Risk Toleransı
            </label>
            <select
              id="profile-risk"
              value={form.risk_tolerance}
              onChange={(event) =>
                setForm({ ...form, risk_tolerance: event.target.value as RiskTolerance })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {RISK_TOLERANCES.map((value) => (
                <option key={value} value={value}>
                  {RISK_TOLERANCE_LABELS[value] ?? value}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="profile-horizon" className="block text-xs font-medium text-slate-600">
              Yatırım Ufku
            </label>
            <select
              id="profile-horizon"
              value={form.investment_horizon}
              onChange={(event) =>
                setForm({
                  ...form,
                  investment_horizon: event.target.value as InvestmentHorizon,
                })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {INVESTMENT_HORIZONS.map((value) => (
                <option key={value} value={value}>
                  {INVESTMENT_HORIZON_LABELS[value] ?? value}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label
              htmlFor="profile-liquidity"
              className="block text-xs font-medium text-slate-600"
            >
              Likidite İhtiyacı
            </label>
            <select
              id="profile-liquidity"
              value={form.liquidity_need}
              onChange={(event) =>
                setForm({ ...form, liquidity_need: event.target.value as LiquidityNeed })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {LIQUIDITY_NEEDS.map((value) => (
                <option key={value} value={value}>
                  {LIQUIDITY_NEED_LABELS[value] ?? value}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="profile-note" className="block text-xs font-medium text-slate-600">
              Değişiklik Notu (opsiyonel)
            </label>
            <input
              id="profile-note"
              value={form.change_note}
              onChange={(event) => setForm({ ...form, change_note: event.target.value })}
              maxLength={500}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div className="sm:col-span-2">
            <label
              htmlFor="profile-objectives"
              className="block text-xs font-medium text-slate-600"
            >
              Hedefler
            </label>
            <textarea
              id="profile-objectives"
              value={form.objectives}
              onChange={(event) => setForm({ ...form, objectives: event.target.value })}
              maxLength={500}
              rows={2}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div className="sm:col-span-2">
            <label
              htmlFor="profile-constraints"
              className="block text-xs font-medium text-slate-600"
            >
              Kısıtlar
            </label>
            <textarea
              id="profile-constraints"
              value={form.constraints}
              onChange={(event) => setForm({ ...form, constraints: event.target.value })}
              maxLength={500}
              rows={2}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div className="flex flex-wrap gap-2 sm:col-span-2">
            <button
              type="submit"
              disabled={saveMutation.isPending}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-60"
            >
              Profili Kaydet
            </button>
            <button
              type="button"
              onClick={() => setMode(null)}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
            >
              Vazgeç
            </button>
          </div>
        </form>
      ) : null}

      {error ? (
        <p role="alert" className="mt-2 text-xs text-red-700">
          {error}
        </p>
      ) : null}

      {revisions.length > 0 ? (
        <details className="mt-4 rounded-lg border border-slate-200 p-3" data-testid="profile-history">
          <summary className="cursor-pointer text-sm font-medium text-slate-700">
            Profil Geçmişi ({revisions.length})
          </summary>
          <ul className="mt-3 space-y-2">
            {revisions.map((revision) => (
              <li
                key={revision.id}
                data-testid={`profile-revision-${revision.version_no}`}
                className="rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-700"
              >
                <p className="font-medium text-slate-800">
                  Sürüm {revision.version_no} ·{" "}
                  {PROFILE_SOURCE_LABELS[revision.change_source] ?? revision.change_source}
                  {revision.created_at
                    ? ` · ${formatIsoDateTime(revision.created_at) ?? revision.created_at}`
                    : ""}
                </p>
                <p className="mt-1">
                  Risk: {RISK_TOLERANCE_LABELS[revision.risk_tolerance] ?? revision.risk_tolerance} ·
                  Ufuk:{" "}
                  {INVESTMENT_HORIZON_LABELS[revision.investment_horizon] ??
                    revision.investment_horizon}{" "}
                  · Likidite:{" "}
                  {LIQUIDITY_NEED_LABELS[revision.liquidity_need] ?? revision.liquidity_need}
                </p>
                {revision.objectives ? <p className="mt-1">Hedefler: {revision.objectives}</p> : null}
                {revision.constraints ? (
                  <p className="mt-1">Kısıtlar: {revision.constraints}</p>
                ) : null}
                {revision.change_note ? (
                  <p className="mt-1">Not: {revision.change_note}</p>
                ) : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
