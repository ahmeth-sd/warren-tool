import { useMemo, useState } from "react";
import type {
  BinanceDecisionItem,
  BinanceEventDecision,
  BinanceValuationInput,
  ImportPreview,
  ImportRow,
  PortfolioAccountView,
} from "../../api/portfolio";
import { formatPortfolioDateTime } from "./portfolioFormat";

const ROW_PAGE_SIZE = 50;

interface BinanceImportPreviewProps {
  preview: ImportPreview;
  accounts: PortfolioAccountView[];
  accountByCurrency: Record<string, string>;
  onAccountChange: (currency: string, value: string) => void;
  onCommit: (payload: {
    event_decisions: BinanceEventDecision[];
    valuations: BinanceValuationInput[];
  }) => Promise<void> | void;
  isCommitting: boolean;
  commitError: string | null;
}

interface SwapPairDraft {
  inIndex: string;
  usdValue: string;
}

interface DecisionDraft {
  action: string;
  valuation: string;
  valuationMethod: string;
  pairs: Record<string, SwapPairDraft>;
}

interface RewardValuationDraft {
  mode: string;
  price: string;
}

interface DecisionOption {
  value: string;
  label: string;
}

function actionOptions(decisionCode: string): DecisionOption[] {
  switch (decisionCode) {
    case "token_migration_confirmation_required":
      return [
        { value: "confirm", label: "Onayla (token migration)" },
        { value: "skip", label: "Atla" },
      ];
    case "transfer_counterparty_decision_required":
      return [
        { value: "confirm", label: "Dış transfer olarak onayla" },
        { value: "skip", label: "Atla" },
      ];
    case "convert_valuation_not_1to1":
      return [
        { value: "classify_swap", label: "Swap olarak sınıflandır" },
        { value: "skip", label: "Atla" },
      ];
    case "convert_pairing_ambiguous":
      return [
        { value: "classify_swaps", label: "Eşleştir (çoklu swap)" },
        { value: "skip", label: "Atla" },
      ];
    default:
      return [{ value: "skip", label: "Atla" }];
  }
}

function decisionKey(item: BinanceDecisionItem, index: number): string {
  return `${item.event_group_id ?? `row-${item.source_rows.join("-")}`}::${item.decision_code}::${index}`;
}

function parseDecimalText(value: string): number | undefined {
  const trimmed = value.trim().replace(",", ".");
  if (!trimmed) return undefined;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : undefined;
}

function rowChange(row: ImportRow): number {
  const parsed = Number((row.change ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
}

function rowLabel(row: ImportRow): string {
  return `#${row.source_row_number ?? row.index} ${row.coin ?? row.symbol ?? "?"} ${row.change ?? ""}`;
}

export function BinanceImportPreview({
  preview,
  accounts,
  accountByCurrency,
  onAccountChange,
  onCommit,
  isCommitting,
  commitError,
}: BinanceImportPreviewProps) {
  const data = preview.binance;
  const [page, setPage] = useState(0);
  const [decisionDrafts, setDecisionDrafts] = useState<Record<string, DecisionDraft>>({});
  const [rewardDrafts, setRewardDrafts] = useState<Record<string, RewardValuationDraft>>({});
  const [smallAssetDrafts, setSmallAssetDrafts] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState(false);

  const rows = preview.rows;
  const pageCount = Math.max(1, Math.ceil(rows.length / ROW_PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const pageRows = useMemo(
    () => rows.slice(safePage * ROW_PAGE_SIZE, (safePage + 1) * ROW_PAGE_SIZE),
    [rows, safePage],
  );
  const rowsByIndex = useMemo(
    () => new Map(rows.map((row) => [row.source_row_number ?? row.index, row])),
    [rows],
  );

  if (!data) {
    return null;
  }

  const summary = data.summary;
  const pendingSummary = data.pending_summary ?? {};
  const pendingItems = data.pending_items ?? [];
  const actionableDecisions = data.decision_items.filter(
    (item) => item.decision_code !== "reward_valuation_required",
  );
  const rewardGroups = data.reward_valuation_groups ?? [];
  const smallAssetEvents = data.events.filter(
    (event) => event.kind === "SMALL_ASSET_EXCHANGE" && event.status === "classified",
  );
  const accountSelected = Boolean(accountByCurrency[data.account_currency ?? "USD"]);
  const sameFileImported = Boolean(data.overlap?.same_file_imported);
  const hasErrors = (summary.error ?? 0) > 0 || (summary.unsupported ?? 0) > 0;
  const canAttemptCommit =
    data.commit_enabled && accountSelected && !isCommitting && !sameFileImported && !hasErrors;
  const blockedReasons = data.commit_blocked_reasons ?? [];

  const updateDecision = (key: string, patch: Partial<DecisionDraft>) => {
    setDecisionDrafts((prev) => {
      const current: DecisionDraft = prev[key] ?? {
        action: "",
        valuation: "",
        valuationMethod: "manual_value",
        pairs: {},
      };
      return { ...prev, [key]: { ...current, ...patch } };
    });
  };

  const updatePair = (key: string, outIndex: number, patch: Partial<SwapPairDraft>) => {
    setDecisionDrafts((prev) => {
      const current: DecisionDraft = prev[key] ?? {
        action: "",
        valuation: "",
        valuationMethod: "manual_value",
        pairs: {},
      };
      const pairKey = String(outIndex);
      const currentPair = current.pairs[pairKey] ?? { inIndex: "", usdValue: "" };
      return {
        ...prev,
        [key]: {
          ...current,
          pairs: { ...current.pairs, [pairKey]: { ...currentPair, ...patch } },
        },
      };
    });
  };

  const rewardGroupKey = (group: {
    coin: string | null;
    date: string;
    reward_category: string;
  }) => `${group.coin ?? ""}|${group.date}|${group.reward_category}`;

  const buildPayload = (): {
    event_decisions: BinanceEventDecision[];
    valuations: BinanceValuationInput[];
  } => {
    const eventDecisions: BinanceEventDecision[] = [];
    actionableDecisions.forEach((item, index) => {
      if (!item.event_group_id) return;
      const draft = decisionDrafts[decisionKey(item, index)];
      if (!draft?.action) return;
      const decision: BinanceEventDecision = {
        event_group_id: item.event_group_id,
        decision_code: item.decision_code,
        action: draft.action,
      };
      if (draft.action === "classify_swap") {
        const valuation = parseDecimalText(draft.valuation);
        if (valuation !== undefined) {
          decision.valuation = valuation;
          decision.valuation_method = "manual_value";
        }
      }
      if (draft.action === "classify_reward") {
        if (draft.valuationMethod === "zero_cost") {
          decision.valuation = 0;
          decision.valuation_method = "zero_cost";
        } else {
          const valuation = parseDecimalText(draft.valuation);
          if (valuation !== undefined) {
            decision.valuation = valuation;
            decision.valuation_method = "manual_value";
          }
        }
      }
      if (draft.action === "classify_swaps") {
        const eventRowIndexes = new Set(item.source_rows);
        const negativeRows = item.source_rows
          .map((sourceIndex) => rowsByIndex.get(sourceIndex))
          .filter(
            (row): row is ImportRow =>
              row !== undefined && eventRowIndexes.has(row.index),
          )
          .filter((row) => rowChange(row) < 0);
        const pairs = negativeRows.flatMap((row) => {
          const pair = draft.pairs[String(row.index)];
          const usdValue = parseDecimalText(pair?.usdValue ?? "");
          if (!pair?.inIndex || usdValue === undefined) return [];
          return [
            {
              out_index: row.index,
              in_index: Number(pair.inIndex),
              usd_value: usdValue,
            },
          ];
        });
        if (pairs.length > 0) decision.pairs = pairs;
      }
      eventDecisions.push(decision);
    });

    const valuations: BinanceValuationInput[] = [];
    for (const group of rewardGroups) {
      const key = rewardGroupKey(group);
      const draft = rewardDrafts[key];
      if (!draft || !group.coin) continue;
      if (draft.mode === "zero_cost") {
        valuations.push({
          coin: group.coin,
          date: group.date,
          total_value: 0,
          valuation_method: "zero_cost",
        });
        continue;
      }
      const price = parseDecimalText(draft.price);
      if (price !== undefined) {
        valuations.push({
          coin: group.coin,
          date: group.date,
          price,
          valuation_method: "manual_value",
        });
      }
    }
    for (const event of smallAssetEvents) {
      const value = parseDecimalText(smallAssetDrafts[event.event_group_id] ?? "");
      if (value === undefined) continue;
      valuations.push({
        event_group_id: event.event_group_id,
        total_value: value,
        valuation_method: "manual_value",
      });
    }
    return { event_decisions: eventDecisions, valuations };
  };

  const submit = () => {
    const payload = buildPayload();
    void Promise.resolve(onCommit(payload)).finally(() => setConfirming(false));
  };

  const eventForDecision = (item: BinanceDecisionItem, index: number) => {
    const draft = decisionDrafts[decisionKey(item, index)];
    if (draft?.action !== "classify_swaps" || !item.event_group_id) return null;
    const eventRows = item.source_rows
      .map((sourceIndex) => rowsByIndex.get(sourceIndex))
      .filter((row): row is ImportRow => row !== undefined);
    const negativeRows = eventRows.filter((row) => rowChange(row) < 0);
    const positiveRows = eventRows.filter((row) => rowChange(row) > 0);
    if (negativeRows.length === 0 || positiveRows.length === 0) return null;
    return { negativeRows, positiveRows };
  };

  return (
    <div className="mt-5 space-y-5" data-testid="binance-import-preview">
      <div className="flex flex-wrap gap-2 text-xs">
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Broker: {preview.broker}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Biçim: Binance Transaction History
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Toplam satır: {summary.total_rows ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Sınıflandırıldı: {summary.classified ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          İşlem türü: {summary.operation_count ?? 0} · Coin: {summary.coin_count ?? 0}
        </span>
        <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
          Kullanıcı kararı: {summary.needs_user_decision ?? 0}
        </span>
        <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
          Değerleme bekleyen: {summary.needs_valuation ?? summary.reward_valuation_required ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Small Asset: {summary.small_asset_exchange_events ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Ödül olayı: {summary.reward_events ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          İç hareket (ledger dışı): {summary.internal_no_ledger ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Already imported: {summary.already_imported_rows ?? 0}
        </span>
        <span className="rounded-full bg-indigo-100 px-3 py-1 font-medium text-indigo-800">
          Pending audit: {pendingSummary.pending_rows ?? summary.pending_rows ?? 0}
        </span>
        <span className="rounded-full bg-indigo-50 px-3 py-1 font-medium text-indigo-700">
          Aday çevrim: {pendingSummary.candidate_pending_events ?? 0}
        </span>
        <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
          Belirsiz pending: {pendingSummary.unresolved_pending_events ?? 0}
        </span>
        {(summary.error ?? 0) > 0 ? (
          <span className="rounded-full bg-red-100 px-3 py-1 font-medium text-red-800">
            Hata: {summary.error}
          </span>
        ) : null}
        {(summary.unsupported ?? 0) > 0 ? (
          <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
            Desteklenmeyen: {summary.unsupported}
          </span>
        ) : null}
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Güçlü ref satırı: {summary.strong_ref_rows ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Duplicate adayı: {summary.duplicate_candidate_rows ?? 0}
        </span>
      </div>

      <div className="rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
        <p className="font-medium">
          Aşama 3.2 — pending audit + doğrulanmış Spot/Earn aktarımı
        </p>
        <p className="mt-1 text-xs">
          Aynı plan/plan_hash yeniden doğrulanır; işlemler, enstrümanlar, batch, kaynak satır
          audit ve pending aday eşleşme kayıtları tek transaction içinde yazılır. DI/Dual
          Savings satırları principal transferi, yield geliri veya opening balance üretmeden
          pending audit olarak korunur; doğrulanmış diğer hareketlerin importunu engellemez.
          Eksik karar/değerleme varsa commit reddedilir. Kaynak saat dilimi:{" "}
          <span className="font-medium">{data.source_timezone_hint}</span>.
          {data.timezone_applied
            ? " UTC dönüşümü uygulandı."
            : " Duvar saati korunuyor; UTC dönüşümü açık kullanıcı onayı gerektirir."}
        </p>
        <p className="mt-1 break-all text-xs" data-testid="binance-plan-hash">
          Plan hash: <span className="font-mono">{data.plan_hash ?? preview.plan_hash ?? "—"}</span>
        </p>
        {sameFileImported ? (
          <p className="mt-1 text-xs font-medium text-red-700">
            Bu dosya hash'i daha önce içe aktarıldı; tekrar aktarım engellendi.
          </p>
        ) : null}
        {(summary.small_asset_exchange_events ?? 0) > 0 ? (
          <p className="mt-1 text-xs">
            Small Asset Exchange: {(summary.small_asset_unknown_value ?? 0)} bilinmeyen değerli;
            bilinmeyen değerde K/Z NULL ve BNB maliyeti bilinmeyen kalır.
          </p>
        ) : null}
        {blockedReasons.length > 0 ? (
          <ul
            className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-amber-900"
            data-testid="binance-blocked-reasons"
          >
            {blockedReasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : null}
      </div>

      <div>
        <h4 className="text-sm font-semibold text-slate-800">Hedef Hesap</h4>
        <p className="mt-1 text-xs text-slate-500">
          Binance kripto işlemleri USD para birimlidir; kripto enstrümanları gerekli coinler için
          aynı transaction içinde oluşturulur/yeniden kullanılır.
        </p>
        <div className="mt-2 flex flex-wrap gap-3">
          {preview.currencies.map((currency) => (
            <label key={currency} className="text-xs font-medium text-slate-600">
              {currency} hesabı
              <select
                aria-label={`${currency} hedef hesabı`}
                value={accountByCurrency[currency] ?? ""}
                onChange={(event) => onAccountChange(currency, event.target.value)}
                className="mt-1 block rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
              >
                <option value="">Seçilmedi</option>
                {accounts.map((account) => (
                  <option key={account.account_id} value={account.account_id}>
                    {account.name} ({account.currency})
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      </div>

      {preview.file_warnings.length > 0 ? (
        <ul className="list-disc space-y-1 pl-5 text-sm text-amber-800">
          {preview.file_warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}
      {preview.reconciliation_warnings.length > 0 ? (
        <ul
          className="list-disc space-y-1 pl-5 text-sm text-amber-800"
          data-testid="binance-reconciliation"
        >
          {preview.reconciliation_warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}

      <div>
        <h4 className="text-sm font-semibold text-slate-800">Sınıflandırma Dağılımı</h4>
        <div className="mt-2 flex flex-wrap gap-2 text-xs">
          {Object.entries(data.classification_counts).map(([key, count]) => (
            <span key={key} className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              {key}: {count}
            </span>
          ))}
        </div>
      </div>

      {pendingItems.length > 0 ? (
        <div data-testid="binance-pending-audit">
          <h4 className="text-sm font-semibold text-slate-800">
            Pending Audit — DI / Dual Savings ({pendingItems.length})
          </h4>
          <p className="mt-1 text-xs text-slate-500">
            Bu satırlar ledger'a yazılmaz; principal transferi, yield geliri veya opening
            balance üretilmez. Aday eşleşme ve belirsiz gruplar kaynak satırlarıyla birlikte
            denetim için saklanır.
          </p>
          <div className="mt-2 max-h-72 overflow-auto rounded-lg border border-indigo-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-indigo-50">
                <tr>
                  <th className="px-2 py-1.5">Durum</th>
                  <th className="px-2 py-1.5">Overlap</th>
                  <th className="px-2 py-1.5">Tür</th>
                  <th className="px-2 py-1.5">Coin</th>
                  <th className="px-2 py-1.5">Satırlar</th>
                  <th className="px-2 py-1.5">Hesap (ham)</th>
                  <th className="px-2 py-1.5">Anapara</th>
                  <th className="px-2 py-1.5">Settlement</th>
                  <th className="px-2 py-1.5">Yield</th>
                  <th className="px-2 py-1.5">CSV signed net</th>
                  <th className="px-2 py-1.5">Not</th>
                </tr>
              </thead>
              <tbody>
                {pendingItems.map((item) => (
                  <tr key={item.event_group_id} className="border-t border-indigo-100 align-top">
                    <td className="px-2 py-1.5 font-medium">{item.pending_status}</td>
                    <td className="px-2 py-1.5">
                      {item.overlap_status ?? "new"}
                      {item.overlap_matched_rows && item.overlap_matched_rows.length > 0
                        ? ` (${item.overlap_matched_rows.join(", ")})`
                        : ""}
                    </td>
                    <td className="px-2 py-1.5">{item.pending_kind ?? item.kind}</td>
                    <td className="px-2 py-1.5 font-medium">{item.coin ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.source_rows.join(", ")}</td>
                    <td className="px-2 py-1.5">{item.account ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.principal_quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.settlement_quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.yield_quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.raw_signed_net ?? "—"}</td>
                    <td className="max-w-[260px] px-2 py-1.5 text-slate-600">{item.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {data.reward_summary ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">Ödül Geliri Özeti</h4>
          <div className="mt-2 flex flex-wrap gap-2 text-xs">
            <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              Toplam ödül olayı: {data.reward_summary.total_events ?? 0}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              Doğrulanmış fiyat: {data.reward_summary.verified_price_events ?? 0}
            </span>
            <span className="rounded-full bg-amber-100 px-3 py-1 text-amber-800">
              Değerleme bekleyen: {data.reward_summary.valuation_required ?? 0}
            </span>
            {Object.entries(data.reward_summary.by_category ?? {}).map(([category, count]) => (
              <span key={category} className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
                {category}: {count}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {rewardGroups.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">
            Ödül Değerleme Grupları ({rewardGroups.length})
          </h4>
          <p className="mt-1 text-xs text-slate-500">
            Doğrulanmış saklı fiyatı olmayan ödüller için coin/tarih bazında birim USD fiyatı
            girin veya açıkça sıfır maliyet seçin. Otomatik sıfır maliyet kullanılmaz.
          </p>
          <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-amber-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-amber-50">
                <tr>
                  <th className="px-2 py-1.5">Coin</th>
                  <th className="px-2 py-1.5">Tarih</th>
                  <th className="px-2 py-1.5">Kategori</th>
                  <th className="px-2 py-1.5">Adet</th>
                  <th className="px-2 py-1.5">Toplam miktar</th>
                  <th className="px-2 py-1.5">Birim USD fiyat</th>
                  <th className="px-2 py-1.5">Açık sıfır maliyet</th>
                </tr>
              </thead>
              <tbody>
                {rewardGroups.map((group) => {
                  const key = rewardGroupKey(group);
                  const draft = rewardDrafts[key] ?? { mode: "manual_value", price: "" };
                  return (
                    <tr key={key} className="border-t border-amber-100 align-top">
                      <td className="px-2 py-1.5 font-medium">{group.coin ?? "—"}</td>
                      <td className="px-2 py-1.5">{group.date}</td>
                      <td className="px-2 py-1.5">{group.reward_category}</td>
                      <td className="px-2 py-1.5">{group.count}</td>
                      <td className="px-2 py-1.5">{group.total_quantity}</td>
                      <td className="px-2 py-1.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Ödül ${group.coin ?? ""} ${group.date} birim USD fiyatı`}
                          value={draft.price}
                          disabled={draft.mode === "zero_cost"}
                          onChange={(event) =>
                            setRewardDrafts((prev) => ({
                              ...prev,
                              [key]: { mode: "manual_value", price: event.target.value },
                            }))
                          }
                          className="w-24 rounded border border-slate-200 px-1 py-1 disabled:bg-slate-100"
                        />
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="checkbox"
                          aria-label={`Ödül ${group.coin ?? ""} ${group.date} açık sıfır maliyet`}
                          checked={draft.mode === "zero_cost"}
                          onChange={(event) =>
                            setRewardDrafts((prev) => ({
                              ...prev,
                              [key]: {
                                mode: event.target.checked ? "zero_cost" : "manual_value",
                                price: event.target.checked ? "" : draft.price,
                              },
                            }))
                          }
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {smallAssetEvents.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">
            Small Assets Exchange (BNB) ({smallAssetEvents.length})
          </h4>
          <p className="mt-1 text-xs text-slate-500">
            USD değeri isteğe bağlıdır. Değer girilmezse kaynak miktar/maliyeti orantısal
            kaldırılır, K/Z NULL ve BNB maliyeti bilinmeyen (NULL) kalır; asla sıfır maliyet
            sayılmaz.
          </p>
          <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-slate-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-50">
                <tr>
                  <th className="px-2 py-1.5">Olay</th>
                  <th className="px-2 py-1.5">Tarih</th>
                  <th className="px-2 py-1.5">Kaynak</th>
                  <th className="px-2 py-1.5">BNB</th>
                  <th className="px-2 py-1.5">Değer durumu</th>
                  <th className="px-2 py-1.5">USD toplam değer (opsiyonel)</th>
                </tr>
              </thead>
              <tbody>
                {smallAssetEvents.map((event) => (
                  <tr key={event.event_group_id} className="border-t border-slate-100 align-top">
                    <td className="px-2 py-1.5 font-mono text-[10px]">{event.event_group_id}</td>
                    <td className="whitespace-nowrap px-2 py-1.5">
                      {formatPortfolioDateTime(event.executed_at)}
                    </td>
                    <td className="px-2 py-1.5">
                      {event.source_coin} {event.source_quantity}
                    </td>
                    <td className="px-2 py-1.5">{event.bnb_quantity}</td>
                    <td className="px-2 py-1.5">
                      {event.valuation_status ?? "unknown"}
                      {event.total_value ? ` (${event.total_value})` : ""}
                    </td>
                    <td className="px-2 py-1.5">
                      <input
                        type="text"
                        inputMode="decimal"
                        aria-label={`Small Asset ${event.event_group_id} USD toplam değer`}
                        value={smallAssetDrafts[event.event_group_id] ?? ""}
                        onChange={(eventChange) =>
                          setSmallAssetDrafts((prev) => ({
                            ...prev,
                            [event.event_group_id]: eventChange.target.value,
                          }))
                        }
                        className="w-24 rounded border border-slate-200 px-1 py-1"
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {actionableDecisions.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">
            Kullanıcı Kararı Gerektiren Olaylar ({actionableDecisions.length})
          </h4>
          <div className="mt-2 max-h-80 overflow-auto rounded-lg border border-amber-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-amber-50">
                <tr>
                  <th className="px-2 py-1.5">Karar</th>
                  <th className="px-2 py-1.5">Tür</th>
                  <th className="px-2 py-1.5">Satırlar</th>
                  <th className="px-2 py-1.5">Coin</th>
                  <th className="px-2 py-1.5">Tarih</th>
                  <th className="px-2 py-1.5">Açıklama</th>
                  <th className="px-2 py-1.5">Karar / Değer</th>
                </tr>
              </thead>
              <tbody>
                {actionableDecisions.map((item, index) => {
                  const key = decisionKey(item, index);
                  const draft = decisionDrafts[key] ?? {
                    action: "",
                    valuation: "",
                    valuationMethod: "manual_value",
                    pairs: {},
                  };
                  const options = actionOptions(item.decision_code);
                  const pairEditor = eventForDecision(item, index);
                  return (
                    <tr key={key} className="border-t border-amber-100 align-top">
                      <td className="px-2 py-1.5 font-medium">{item.decision_code}</td>
                      <td className="px-2 py-1.5">{item.kind}</td>
                      <td className="px-2 py-1.5">{item.source_rows.join(", ")}</td>
                      <td className="px-2 py-1.5">{item.coins.join(", ") || "—"}</td>
                      <td className="whitespace-nowrap px-2 py-1.5">
                        {formatPortfolioDateTime(item.executed_at)}
                      </td>
                      <td className="px-2 py-1.5">{item.message}</td>
                      <td className="space-y-1 px-2 py-1.5">
                        <select
                          aria-label={`Karar ${item.decision_code} ${item.event_group_id ?? index}`}
                          value={draft.action}
                          onChange={(event) =>
                            updateDecision(key, { action: event.target.value })
                          }
                          className="rounded border border-slate-300 bg-white px-1 py-1"
                        >
                          <option value="">Seçilmedi</option>
                          {options.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </select>
                        {draft.action === "classify_swap" ? (
                          <label className="block text-[11px] text-slate-600">
                            USD toplam değer
                            <input
                              type="text"
                              inputMode="decimal"
                              aria-label={`Swap USD değeri ${item.event_group_id ?? index}`}
                              value={draft.valuation}
                              onChange={(event) =>
                                updateDecision(key, { valuation: event.target.value })
                              }
                              className="mt-0.5 block w-24 rounded border border-slate-200 px-1 py-1"
                            />
                          </label>
                        ) : null}
                        {draft.action === "classify_reward" ? (
                          <div className="space-y-1">
                            <label className="block text-[11px] text-slate-600">
                              USD toplam değer
                              <input
                                type="text"
                                inputMode="decimal"
                                aria-label={`Dual Savings USD değeri ${item.event_group_id ?? index}`}
                                value={draft.valuation}
                                disabled={draft.valuationMethod === "zero_cost"}
                                onChange={(event) =>
                                  updateDecision(key, {
                                    valuation: event.target.value,
                                    valuationMethod: "manual_value",
                                  })
                                }
                                className="mt-0.5 block w-24 rounded border border-slate-200 px-1 py-1 disabled:bg-slate-100"
                              />
                            </label>
                            <label className="flex items-center gap-1 text-[11px] text-slate-600">
                              <input
                                type="checkbox"
                                aria-label={`Dual Savings açık sıfır maliyet ${item.event_group_id ?? index}`}
                                checked={draft.valuationMethod === "zero_cost"}
                                onChange={(event) =>
                                  updateDecision(key, {
                                    valuationMethod: event.target.checked
                                      ? "zero_cost"
                                      : "manual_value",
                                  })
                                }
                              />
                              Açık sıfır maliyet
                            </label>
                          </div>
                        ) : null}
                        {pairEditor ? (
                          <div className="space-y-1">
                            {pairEditor.negativeRows.map((outRow) => {
                              const pairKey = String(outRow.index);
                              const pair = draft.pairs[pairKey] ?? {
                                inIndex: "",
                                usdValue: "",
                              };
                              return (
                                <div key={pairKey} className="flex flex-wrap items-center gap-1">
                                  <span className="text-[11px] font-medium">
                                    {rowLabel(outRow)} →
                                  </span>
                                  <select
                                    aria-label={`Convert hedef ${outRow.index}`}
                                    value={pair.inIndex}
                                    onChange={(event) =>
                                      updatePair(key, outRow.index, {
                                        inIndex: event.target.value,
                                      })
                                    }
                                    className="rounded border border-slate-200 bg-white px-1 py-0.5 text-[11px]"
                                  >
                                    <option value="">Hedef seç</option>
                                    {pairEditor.positiveRows.map((inRow) => (
                                      <option
                                        key={inRow.index}
                                        value={inRow.index}
                                        disabled={Object.values(draft.pairs).some(
                                          (existing) =>
                                            existing.inIndex === String(inRow.index) &&
                                            existing !== pair,
                                        )}
                                      >
                                        {rowLabel(inRow)}
                                      </option>
                                    ))}
                                  </select>
                                  <input
                                    type="text"
                                    inputMode="decimal"
                                    aria-label={`Convert USD değeri ${outRow.index}`}
                                    placeholder="USD"
                                    value={pair.usdValue}
                                    onChange={(event) =>
                                      updatePair(key, outRow.index, {
                                        usdValue: event.target.value,
                                      })
                                    }
                                    className="w-16 rounded border border-slate-200 px-1 py-0.5 text-[11px]"
                                  />
                                </div>
                              );
                            })}
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <div>
        <h4 className="text-sm font-semibold text-slate-800">
          Sınıflandırma ve Olay Gruplama ({data.operation_counts.length} operation)
        </h4>
        <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                <th className="px-2 py-1.5">Operation</th>
                <th className="px-2 py-1.5">Satır</th>
                <th className="px-2 py-1.5">Sınıf</th>
                <th className="px-2 py-1.5">Durumlar</th>
                <th className="px-2 py-1.5">Karar</th>
                <th className="px-2 py-1.5">Coin</th>
              </tr>
            </thead>
            <tbody>
              {data.operation_counts.map((item) => (
                <tr key={item.operation} className="border-t border-slate-100 align-top">
                  <td className="px-2 py-1.5 font-medium">{item.operation}</td>
                  <td className="px-2 py-1.5">{item.count}</td>
                  <td className="px-2 py-1.5">{item.classification.join(", ")}</td>
                  <td className="px-2 py-1.5">
                    {Object.entries(item.status_counts)
                      .map(([status, count]) => `${status}: ${count}`)
                      .join(" · ")}
                  </td>
                  <td className="px-2 py-1.5">{item.decision_required_count}</td>
                  <td className="px-2 py-1.5">{item.coin_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {data.pairing_notes.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">
            Eşleştirme Notları ve Belirsizlikler ({data.pairing_notes.length})
          </h4>
          <div className="mt-2 max-h-48 overflow-auto rounded-lg border border-slate-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-50">
                <tr>
                  <th className="px-2 py-1.5">Tür</th>
                  <th className="px-2 py-1.5">Yöntem</th>
                  <th className="px-2 py-1.5">Belirsiz</th>
                  <th className="px-2 py-1.5">Satırlar</th>
                  <th className="px-2 py-1.5">Not</th>
                </tr>
              </thead>
              <tbody>
                {data.pairing_notes.map((note, index) => (
                  <tr
                    key={`${note.event_group_id}-${index}`}
                    className="border-t border-slate-100 align-top"
                  >
                    <td className="px-2 py-1.5">{note.kind}</td>
                    <td className="px-2 py-1.5">{note.method}</td>
                    <td className="px-2 py-1.5">{note.ambiguous ? "Evet" : "Hayır"}</td>
                    <td className="px-2 py-1.5">{note.source_rows.join(", ")}</td>
                    <td className="px-2 py-1.5">{note.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <div>
        <h4 className="text-sm font-semibold text-slate-800">
          Coin Bazında Net Değişim ve Açılış Bakiyesi İhtiyacı ({data.coin_reconciliation.length})
        </h4>
        <div className="mt-2 max-h-80 overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                <th className="px-2 py-1.5">Coin</th>
                <th className="px-2 py-1.5">Satır</th>
                <th className="px-2 py-1.5">Ham net</th>
                <th className="px-2 py-1.5">Ledger net</th>
                <th className="px-2 py-1.5">Açılış gerekli</th>
                <th className="px-2 py-1.5">Min. açılış</th>
                <th className="px-2 py-1.5">Not</th>
              </tr>
            </thead>
            <tbody>
              {data.coin_reconciliation.map((item) => (
                <tr key={item.coin} className="border-t border-slate-100 align-top">
                  <td className="px-2 py-1.5 font-medium">{item.coin}</td>
                  <td className="px-2 py-1.5">{item.row_count}</td>
                  <td
                    className="px-2 py-1.5"
                    title={`${item.raw_net_direction}: ${item.raw_net_quantity}`}
                  >
                    {item.raw_net_quantity}
                  </td>
                  <td
                    className="px-2 py-1.5"
                    title={`${item.ledger_net_direction}: ${item.ledger_net_quantity}`}
                  >
                    {item.ledger_net_quantity}
                  </td>
                  <td className="px-2 py-1.5">
                    {item.opening_balance_required ? (
                      <span className="font-medium text-amber-800">Evet</span>
                    ) : (
                      "Hayır"
                    )}
                  </td>
                  <td className="px-2 py-1.5">{item.minimum_opening_quantity}</td>
                  <td className="px-2 py-1.5">{item.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {commitError ? (
        <p role="alert" className="text-sm text-red-700">
          Aktarım yapılamadı (hiçbir işlem yazılmadı): {commitError}
        </p>
      ) : null}

      {data.commit_enabled ? (
        !confirming ? (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            disabled={!canAttemptCommit}
            className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-40"
          >
            Binance Aktarımını Onayla...
          </button>
        ) : (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
            <p className="text-sm text-amber-900">
              Plan doğrulanacak; seçilen kararlar/değerlemelerle işlemler, kripto enstrümanları,
              batch ve kaynak satır audit kayıtları tek transaction içinde yazılacak. Onaylıyor
              musunuz?
            </p>
            <button
              type="button"
              onClick={submit}
              disabled={isCommitting}
              className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
            >
              {isCommitting ? "Aktarılıyor..." : "Evet, Aktar"}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm"
            >
              Vazgeç
            </button>
          </div>
        )
      ) : null}

      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-sm font-semibold text-slate-800">
            Kaynak Satırlar ({rows.length}) — sayfa {safePage + 1}/{pageCount}
          </h4>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setPage((value) => Math.max(0, value - 1))}
              disabled={safePage === 0}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-40"
            >
              Önceki
            </button>
            <button
              type="button"
              onClick={() => setPage((value) => Math.min(pageCount - 1, value + 1))}
              disabled={safePage >= pageCount - 1}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-40"
            >
              Sonraki
            </button>
          </div>
        </div>
        <div className="mt-2 max-h-96 overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                <th className="px-2 py-1.5">#</th>
                <th className="px-2 py-1.5">Tarih</th>
                <th className="px-2 py-1.5">Hesap</th>
                <th className="px-2 py-1.5">Operation</th>
                <th className="px-2 py-1.5">Coin</th>
                <th className="px-2 py-1.5">Değişim</th>
                <th className="px-2 py-1.5">Sınıf</th>
                <th className="px-2 py-1.5">Durum</th>
                <th className="px-2 py-1.5">Karar</th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((row) => (
                <tr key={row.index} className="border-t border-slate-100 align-top">
                  <td className="px-2 py-1.5">{row.source_row_number ?? row.index}</td>
                  <td className="whitespace-nowrap px-2 py-1.5">
                    {formatPortfolioDateTime(row.executed_at)}
                  </td>
                  <td className="px-2 py-1.5">{row.account ?? "—"}</td>
                  <td className="px-2 py-1.5">{row.operation ?? row.section}</td>
                  <td className="px-2 py-1.5 font-medium">{row.coin ?? row.symbol ?? "—"}</td>
                  <td className="px-2 py-1.5">{row.change ?? "—"}</td>
                  <td className="px-2 py-1.5">
                    {row.classification ?? row.transaction_type ?? "—"}
                    {row.reward_category ? (
                      <span className="block text-slate-400">{row.reward_category}</span>
                    ) : null}
                  </td>
                  <td className="px-2 py-1.5">
                    <span
                      className={
                        row.status === "classified"
                          ? "font-medium text-emerald-700"
                          : row.status === "internal_no_ledger"
                            ? "font-medium text-slate-600"
                            : row.status === "error"
                              ? "font-medium text-red-700"
                              : "font-medium text-amber-700"
                      }
                    >
                      {row.status}
                    </span>
                    {row.overlap_status === "exact" ? (
                      <span className="block text-amber-700">already_imported</span>
                    ) : null}
                  </td>
                  <td className="px-2 py-1.5">
                    {(row.decision_codes ?? []).join(", ") || "—"}
                    {row.errors.length > 0 ? (
                      <span className="block text-red-700">{row.errors.join(" ")}</span>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <details className="text-xs text-slate-600">
        <summary className="cursor-pointer font-medium">Duplicate politikası</summary>
        <ul className="mt-1 list-disc space-y-1 pl-5">
          {data.duplicate_policy.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}
