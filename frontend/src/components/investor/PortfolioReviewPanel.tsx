import { useState } from "react";
import { ApiError } from "../../api/client";
import {
  PORTFOLIO_REVIEW_CURRENCIES,
  PORTFOLIO_REVIEW_OPTIONAL_FIELDS,
  portfolioReviewErrorMessage,
  useDeletePortfolioReview,
  useGeneratePortfolioReview,
  usePortfolioReviewDetail,
  usePortfolioReviewList,
  usePreviewPortfolioReview,
  type PortfolioReviewCurrency,
  type PortfolioReviewDetail,
  type PortfolioReviewOptionalField,
  type PortfolioReviewPreview,
  type PortfolioReviewSelections,
} from "../../api/portfolioReviews";
import { formatIsoDateTime } from "../chart/timeFormat";

const CURRENCY_LABELS: Record<PortfolioReviewCurrency, string> = {
  TRY: "Türk Lirası (TRY)",
  USD: "ABD Doları (USD)",
  EUR: "Euro (EUR)",
};

const OPTIONAL_FIELD_LABELS: Record<PortfolioReviewOptionalField, string> = {
  objectives: "Profil hedeflerini dahil et",
  constraints: "Profil kısıtlarını dahil et",
  thesis: "Karar gerekçelerini dahil et",
  expectation: "Karar beklentilerini dahil et",
  change_reason: "Karar değişiklik nedenlerini dahil et",
};

function formatConsentTime(iso: string): string {
  const formatted = formatIsoDateTime(iso);
  return formatted ? `${formatted} (UTC)` : iso;
}

function ReviewDetail({
  detail,
  confirmingDelete,
  busy,
  onAskDelete,
  onCancelDelete,
  onConfirmDelete,
}: {
  detail: PortfolioReviewDetail;
  confirmingDelete: boolean;
  busy: boolean;
  onAskDelete: () => void;
  onCancelDelete: () => void;
  onConfirmDelete: () => void;
}) {
  const content = detail.report_json;
  return (
    <section
      aria-label="Portföy değerlendirmesi detayı"
      data-testid="portfolio-review-detail"
      className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-slate-900">{content.headline}</h4>
          <p className="mt-1 text-xs text-slate-500">
            {detail.reporting_currency} · {detail.provider_name}/{detail.model_name} · Onay:{" "}
            {formatConsentTime(detail.consent_confirmed_at)}
          </p>
        </div>
        {!confirmingDelete ? (
          <button
            type="button"
            onClick={onAskDelete}
            disabled={busy}
            className="rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-60"
          >
            Değerlendirmeyi Sil
          </button>
        ) : null}
      </div>

      {confirmingDelete ? (
        <div
          role="alertdialog"
          aria-label="Değerlendirme silme onayı"
          className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-900"
        >
          <p>
            Bu kayıt, onaylanan bağlam ve rapor kalıcı olarak silinecek. Silinen kayıt yeniden
            kullanılamaz.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={onConfirmDelete}
              disabled={busy}
              className="rounded-md bg-red-700 px-3 py-1.5 font-medium text-white hover:bg-red-800 disabled:opacity-60"
            >
              Silmeyi Onayla
            </button>
            <button
              type="button"
              onClick={onCancelDelete}
              disabled={busy}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-60"
            >
              Vazgeç
            </button>
          </div>
        </div>
      ) : null}

      <div className="mt-3 space-y-3 text-sm text-slate-700">
        <div>
          <h5 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Yönetici Özeti
          </h5>
          <p className="mt-1 whitespace-pre-wrap">{content.executive_summary}</p>
        </div>
        <div>
          <h5 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Portföy Yapısı
          </h5>
          <p className="mt-1 whitespace-pre-wrap">{content.portfolio_observations}</p>
        </div>
        <div>
          <h5 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Profil Değerlendirmesi
          </h5>
          <p className="mt-1 whitespace-pre-wrap">{content.profile_considerations}</p>
        </div>
        <div>
          <h5 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Karar Bağlamı
          </h5>
          <p className="mt-1 whitespace-pre-wrap">{content.decision_context}</p>
        </div>
        <div>
          <h5 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Bilgi Boşlukları
          </h5>
          {content.information_gaps.length > 0 ? (
            <ul className="mt-1 list-disc space-y-1 pl-5">
              {content.information_gaps.map((gap, index) => (
                <li key={`${index}-${gap}`}>{gap}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-1">Belirgin bir bilgi boşluğu belirtilmedi.</p>
          )}
        </div>
        <div>
          <h5 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Veri Kalitesi ve Sınırlamalar
          </h5>
          <p className="mt-1 whitespace-pre-wrap">
            {content.limitations ?? "Belirgin ek sınırlama belirtilmedi."}
          </p>
        </div>
      </div>

      <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
        Bu değerlendirme yatırım tavsiyesi, uygunluk puanı veya getiri garantisi değildir.
      </p>

      <details className="mt-3 text-xs text-slate-600">
        <summary className="cursor-pointer font-medium">Onaylanan bağlam (JSON)</summary>
        <pre
          data-testid="portfolio-review-approved-payload"
          className="mt-2 overflow-x-auto rounded-md bg-white p-2"
        >
          {JSON.stringify(detail.input_snapshot_json, null, 2)}
        </pre>
      </details>
      <details className="mt-2 text-xs text-slate-600">
        <summary className="cursor-pointer font-medium">Markdown rapor</summary>
        <pre
          data-testid="portfolio-review-markdown"
          className="mt-2 overflow-x-auto whitespace-pre-wrap rounded-md bg-white p-2"
        >
          {detail.report_markdown}
        </pre>
      </details>
    </section>
  );
}

export function PortfolioReviewPanel() {
  const listQuery = usePortfolioReviewList();
  const previewMutation = usePreviewPortfolioReview();
  const generateMutation = useGeneratePortfolioReview();
  const deleteMutation = useDeletePortfolioReview();

  const [reportingCurrency, setReportingCurrency] = useState<PortfolioReviewCurrency>("TRY");
  const [includeAbsoluteAmounts, setIncludeAbsoluteAmounts] = useState(false);
  const [optionalFields, setOptionalFields] = useState<PortfolioReviewOptionalField[]>([]);
  const [preview, setPreview] = useState<PortfolioReviewPreview | null>(null);
  const [consent, setConsent] = useState(false);
  const [force, setForce] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const detailQuery = usePortfolioReviewDetail(selectedId);
  const detail = detailQuery.data;

  const currentSelections = (): PortfolioReviewSelections => ({
    reporting_currency: reportingCurrency,
    include_absolute_amounts: includeAbsoluteAmounts,
    included_optional_fields: optionalFields,
  });

  const resetPreview = () => {
    setPreview(null);
    setConsent(false);
    setError(null);
    setFeedback(null);
  };

  const toggleOptionalField = (field: PortfolioReviewOptionalField) => {
    setOptionalFields((current) =>
      current.includes(field) ? current.filter((item) => item !== field) : [...current, field],
    );
    resetPreview();
  };

  const handlePreview = async () => {
    setError(null);
    setFeedback(null);
    try {
      const result = await previewMutation.mutateAsync(currentSelections());
      setPreview(result);
      setConsent(false);
    } catch (caught) {
      setPreview(null);
      setConsent(false);
      setError(portfolioReviewErrorMessage(caught));
    }
  };

  const handleGenerate = async () => {
    if (!preview || !consent) {
      return;
    }
    setError(null);
    setFeedback(null);
    try {
      const result = await generateMutation.mutateAsync({
        ...currentSelections(),
        consent: true,
        payload_hash: preview.payload_hash,
        force,
      });
      setFeedback(
        result.reused
          ? "Mevcut değerlendirme yeniden kullanıldı (yeni sağlayıcı çağrısı yapılmadı)."
          : "Değerlendirme oluşturuldu ve onaylanan bağlam arşivlendi.",
      );
      setSelectedId(result.report.id);
      setConsent(false);
    } catch (caught) {
      setError(portfolioReviewErrorMessage(caught));
      if (caught instanceof ApiError && caught.status === 409) {
        setPreview(null);
        setConsent(false);
      }
    }
  };

  const handleDelete = async (reportId: number) => {
    setError(null);
    setFeedback(null);
    try {
      await deleteMutation.mutateAsync(reportId);
      if (selectedId === reportId) {
        setSelectedId(null);
      }
      setConfirmDeleteId(null);
      setFeedback("Değerlendirme, onaylanan bağlam ve rapor kalıcı olarak silindi.");
    } catch (caught) {
      setError(portfolioReviewErrorMessage(caught));
    }
  };

  const previewBusy = previewMutation.isPending;
  const generateBusy = generateMutation.isPending;
  const deleteBusy = deleteMutation.isPending;

  return (
    <section
      aria-label="Portföy ve Profil AI Değerlendirmesi"
      data-testid="portfolio-review-panel"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <h3 className="text-base font-semibold text-slate-900">
            Portföy ve Profil AI Değerlendirmesi
          </h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Yapay zeka sağlayıcısı yalnızca aşağıda önizleyip açıkça onayladığınız minimize
            bağlamı alır. Varsayılan olarak yalnız dağılım/getiri yüzdeleri, yapılandırılmış
            profil ve açık karar özetleri gönderilir; hesap/broker adları, işlem notları ve ham
            işlem defteri her zaman hariçtir.
          </p>
        </div>
      </div>

      <div className="mt-4 grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="portfolio-review-currency"
            className="block text-xs font-medium text-slate-600"
          >
            Değerlendirme Para Birimi
          </label>
          <select
            id="portfolio-review-currency"
            value={reportingCurrency}
            onChange={(event) => {
              setReportingCurrency(event.target.value as PortfolioReviewCurrency);
              resetPreview();
            }}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            {PORTFOLIO_REVIEW_CURRENCIES.map((currency) => (
              <option key={currency} value={currency}>
                {CURRENCY_LABELS[currency]}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-2 text-sm text-slate-700">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={includeAbsoluteAmounts}
              onChange={(event) => {
                setIncludeAbsoluteAmounts(event.target.checked);
                resetPreview();
              }}
            />
            Mutlak portföy tutarlarını dahil et
          </label>
          {PORTFOLIO_REVIEW_OPTIONAL_FIELDS.map((field) => (
            <label key={field} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={optionalFields.includes(field)}
                onChange={() => toggleOptionalField(field)}
              />
              {OPTIONAL_FIELD_LABELS[field]}
            </label>
          ))}
        </div>
      </div>

      <div className="mt-3">
        <button
          type="button"
          onClick={() => void handlePreview()}
          disabled={previewBusy || generateBusy}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-60"
        >
          {previewBusy ? "Önizleme hazırlanıyor..." : "Önizlemeyi Getir"}
        </button>
        <p className="mt-1 text-xs text-slate-500">
          Önizleme sağlayıcı çağırmaz; sağlayıcıya gidecek tam JSON'u ve hash değerini gösterir.
        </p>
      </div>

      {preview ? (
        <section
          aria-label="Onaylanacak bağlam"
          data-testid="portfolio-review-preview"
          className="mt-3 rounded-lg border border-sky-200 bg-sky-50 p-3"
        >
          <h4 className="text-sm font-semibold text-slate-900">Onaylanacak Bağlam</h4>
          <p className="mt-1 break-all text-xs text-slate-600">
            Payload hash: <code>{preview.payload_hash}</code>
          </p>
          <p className="mt-1 text-xs text-slate-600">
            Raporlama para birimi: {preview.reporting_currency} · Mutlak tutarlar:{" "}
            {preview.include_absolute_amounts ? "dahil" : "hariç"} · Seçilen opsiyonel alanlar:{" "}
            {preview.included_optional_fields.length > 0
              ? preview.included_optional_fields.join(", ")
              : "yok"}
          </p>
          {preview.decisions_truncated ? (
            <p
              data-testid="portfolio-review-truncated-warning"
              className="mt-2 rounded-md border border-amber-300 bg-amber-50 px-2 py-1.5 text-xs text-amber-900"
            >
              Açık kararların toplamı {preview.decisions_total_open}; deterministik 25 kayıt
              sınırı nedeniyle bir kısmı bağlama dahil edilmedi.
            </p>
          ) : null}
          <div className="mt-2 grid gap-2 text-xs text-slate-700 sm:grid-cols-2">
            <div>
              <h5 className="font-semibold text-slate-800">Dahil edilen alanlar</h5>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {preview.included_fields.map((field) => (
                  <li key={field}>{field}</li>
                ))}
              </ul>
            </div>
            <div>
              <h5 className="font-semibold text-slate-800">Hariç tutulan alanlar</h5>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {preview.excluded_fields.map((field) => (
                  <li key={field}>{field}</li>
                ))}
              </ul>
            </div>
          </div>
          <details className="mt-2 text-xs text-slate-700">
            <summary className="cursor-pointer font-medium">
              Sağlayıcıya gönderilecek tam JSON
            </summary>
            <pre
              data-testid="portfolio-review-payload"
              className="mt-2 max-h-80 overflow-auto rounded-md bg-white p-2"
            >
              {JSON.stringify(preview.payload, null, 2)}
            </pre>
          </details>
          <div className="mt-3 space-y-2 rounded-md border border-sky-200 bg-white/80 p-3 text-sm text-slate-700">
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                checked={consent}
                onChange={(event) => setConsent(event.target.checked)}
                disabled={generateBusy}
                className="mt-0.5"
              />
              <span>Bu bağlamın yapay zeka sağlayıcısına gönderilmesini onaylıyorum</span>
            </label>
            <label className="flex items-center gap-2 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={force}
                onChange={(event) => setForce(event.target.checked)}
                disabled={generateBusy}
              />
              Zorla yeni değerlendirme üret
            </label>
            <button
              type="button"
              onClick={() => void handleGenerate()}
              disabled={!consent || generateBusy || previewBusy}
              className="rounded-md bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
            >
              {generateBusy ? "Değerlendirme üretiliyor..." : "Onayla ve Değerlendirmeyi Üret"}
            </button>
          </div>
        </section>
      ) : null}

      {error ? (
        <p role="alert" className="mt-3 text-xs text-red-700">
          {error}
        </p>
      ) : null}
      {feedback ? (
        <p role="status" className="mt-3 text-sm text-emerald-700">
          {feedback}
        </p>
      ) : null}

      <section aria-label="Değerlendirme arşivi" className="mt-5 border-t border-slate-200 pt-4">
        <h4 className="text-sm font-semibold text-slate-900">Değerlendirme Arşivi</h4>
        {listQuery.isLoading ? (
          <p className="mt-2 text-xs text-slate-500">Değerlendirme arşivi yükleniyor...</p>
        ) : listQuery.isError ? (
          <div className="mt-2 text-xs text-red-700">
            <p role="alert">{portfolioReviewErrorMessage(listQuery.error)}</p>
            <button
              type="button"
              onClick={() => void listQuery.refetch()}
              className="mt-1 rounded-md border border-slate-300 bg-white px-2 py-1 text-slate-700 hover:bg-slate-100"
            >
              Tekrar Dene
            </button>
          </div>
        ) : listQuery.data && listQuery.data.items.length > 0 ? (
          <ul className="mt-2 space-y-2">
            {listQuery.data.items.map((item) => (
              <li
                key={item.id}
                data-testid={`portfolio-review-row-${item.id}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm"
              >
                <div>
                  <p className="font-medium text-slate-900">{item.headline}</p>
                  <p className="text-xs text-slate-500">
                    {item.reporting_currency} · {item.model_name} · Onay:{" "}
                    {formatConsentTime(item.consent_confirmed_at)}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedId(item.id);
                    setConfirmDeleteId(null);
                    setError(null);
                    setFeedback(null);
                  }}
                  className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                >
                  Değerlendirmeyi Görüntüle
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p data-testid="portfolio-review-empty-state" className="mt-2 text-xs text-slate-500">
            Henüz onaylı bir AI değerlendirmesi yok.
          </p>
        )}

        {selectedId !== null ? (
          detailQuery.isLoading ? (
            <p className="mt-3 text-xs text-slate-500">Değerlendirme detayı yükleniyor...</p>
          ) : detailQuery.isError ? (
            <p role="alert" className="mt-3 text-xs text-red-700">
              {portfolioReviewErrorMessage(detailQuery.error)}
            </p>
          ) : detail ? (
            <ReviewDetail
              detail={detail}
              confirmingDelete={confirmDeleteId === detail.id}
              busy={deleteBusy}
              onAskDelete={() => setConfirmDeleteId(detail.id)}
              onCancelDelete={() => setConfirmDeleteId(null)}
              onConfirmDelete={() => void handleDelete(detail.id)}
            />
          ) : null
        ) : null}
      </section>
    </section>
  );
}
