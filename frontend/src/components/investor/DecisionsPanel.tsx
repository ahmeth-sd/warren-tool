import { useState, type FormEvent } from "react";
import { useInstruments } from "../../api/instruments";
import {
  investorErrorMessage,
  useCloseDecision,
  useCreateDecision,
  useDecisionDetail,
  useUpdateDecision,
  type DecisionChangeType,
  type DecisionCreatePayload,
  type DecisionRecord,
} from "../../api/investor";
import { useManualAssets } from "../../api/portfolio";
import { formatIsoDateTime } from "../chart/timeFormat";
import {
  DECISION_CHANGE_TYPE_LABELS,
  DECISION_STATUS_LABELS,
} from "./investorFormat";

interface DecisionsPanelProps {
  decisions: DecisionRecord[];
}

interface CreateFormState {
  target: string;
  thesis: string;
  expectation: string;
  review_date: string;
}

interface EditFormState {
  thesis: string;
  expectation: string;
  review_date: string;
  change_type: DecisionChangeType;
  change_reason: string;
}

const EMPTY_CREATE: CreateFormState = {
  target: "portfolio",
  thesis: "",
  expectation: "",
  review_date: "",
};

function targetPayload(target: string): Pick<DecisionCreatePayload, "instrument_id" | "manual_asset_id"> {
  if (target.startsWith("instrument:")) {
    return { instrument_id: Number(target.split(":")[1]), manual_asset_id: null };
  }
  if (target.startsWith("manual_asset:")) {
    return { instrument_id: null, manual_asset_id: Number(target.split(":")[1]) };
  }
  return { instrument_id: null, manual_asset_id: null };
}

export function DecisionsPanel({ decisions }: DecisionsPanelProps) {
  const instrumentsQuery = useInstruments();
  const manualAssetsQuery = useManualAssets();
  const createMutation = useCreateDecision();
  const updateMutation = useUpdateDecision();
  const closeMutation = useCloseDecision();

  const [showCreate, setShowCreate] = useState(false);
  const [createForm, setCreateForm] = useState<CreateFormState>(EMPTY_CREATE);
  const [createError, setCreateError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<EditFormState | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [closingId, setClosingId] = useState<number | null>(null);
  const [closeReason, setCloseReason] = useState("");
  const [closeError, setCloseError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const detailQuery = useDecisionDetail(expandedId);

  const instruments = instrumentsQuery.data ?? [];
  const manualAssets = manualAssetsQuery.data ?? [];

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    setCreateError(null);
    setFeedback(null);
    if (!createForm.thesis.trim()) {
      setCreateError("Gerekçe zorunludur.");
      return;
    }
    try {
      const created = await createMutation.mutateAsync({
        ...targetPayload(createForm.target),
        thesis: createForm.thesis.trim(),
        expectation: createForm.expectation.trim() || null,
        review_date: createForm.review_date || null,
      });
      setFeedback(`Karar kaydı oluşturuldu: ${created.target_label}`);
      setCreateForm(EMPTY_CREATE);
      setShowCreate(false);
    } catch (caught) {
      setCreateError(investorErrorMessage(caught));
    }
  };

  const startEdit = (decision: DecisionRecord) => {
    setEditingId(decision.id);
    setEditError(null);
    setActionError(null);
    setClosingId(null);
    setEditForm({
      thesis: decision.thesis,
      expectation: decision.expectation ?? "",
      review_date: decision.review_date ?? "",
      change_type: "updated",
      change_reason: "",
    });
  };

  const handleUpdate = async (event: FormEvent) => {
    event.preventDefault();
    if (editingId === null || editForm === null) {
      return;
    }
    setEditError(null);
    if (!editForm.thesis.trim()) {
      setEditError("Gerekçe zorunludur.");
      return;
    }
    if (!editForm.change_reason.trim()) {
      setEditError("Değişiklik nedeni zorunludur.");
      return;
    }
    try {
      const updated = await updateMutation.mutateAsync({
        decisionId: editingId,
        payload: {
          thesis: editForm.thesis.trim(),
          expectation: editForm.expectation.trim() || null,
          review_date: editForm.review_date || null,
          change_type: editForm.change_type,
          change_reason: editForm.change_reason.trim(),
        },
      });
      setFeedback(`Karar güncellendi (sürüm ${updated.version_no}).`);
      setEditingId(null);
      setEditForm(null);
    } catch (caught) {
      setEditError(investorErrorMessage(caught));
    }
  };

  const handleClose = async (event: FormEvent) => {
    event.preventDefault();
    if (closingId === null) {
      return;
    }
    setCloseError(null);
    try {
      await closeMutation.mutateAsync({
        decisionId: closingId,
        changeReason: closeReason.trim() || null,
      });
      setFeedback("Karar kaydı kapatıldı. Kapalı kararlar yeniden açılamaz.");
      setClosingId(null);
      setCloseReason("");
    } catch (caught) {
      setCloseError(investorErrorMessage(caught));
    }
  };

  return (
    <section
      aria-label="Karar Günlüğü"
      data-testid="decisions-panel"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900">Karar Günlüğü</h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Opsiyonel karar gerekçeleriniz ve beklentileriniz. Alım anında, sonrasında veya
            görüşünüz değiştiğinde kayıt ekleyebilirsiniz; hiçbir işlem için zorunlu değildir.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setShowCreate((value) => !value);
            setCreateError(null);
          }}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700"
        >
          Yeni Karar Kaydı
        </button>
      </div>

      {feedback ? (
        <p role="status" className="mt-3 text-sm text-emerald-700">
          {feedback}
        </p>
      ) : null}
      {actionError ? (
        <p role="alert" className="mt-2 text-xs text-red-700">
          {actionError}
        </p>
      ) : null}

      {showCreate ? (
        <form
          onSubmit={(event) => void handleCreate(event)}
          className="mt-4 grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2"
        >
          <div className="sm:col-span-2">
            <label htmlFor="decision-target" className="block text-xs font-medium text-slate-600">
              Hedef
            </label>
            <select
              id="decision-target"
              value={createForm.target}
              onChange={(event) =>
                setCreateForm({ ...createForm, target: event.target.value })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              <option value="portfolio">Portföy düzeyi</option>
              {instruments.map((instrument) => (
                <option key={`instrument-${instrument.id}`} value={`instrument:${instrument.id}`}>
                  {instrument.symbol} — {instrument.name} ({instrument.exchange})
                </option>
              ))}
              {manualAssets.map((asset) => (
                <option key={`manual-${asset.id}`} value={`manual_asset:${asset.id}`}>
                  {asset.symbol} — {asset.name} (Manuel varlık)
                </option>
              ))}
            </select>
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="decision-thesis" className="block text-xs font-medium text-slate-600">
              Gerekçe
            </label>
            <textarea
              id="decision-thesis"
              value={createForm.thesis}
              onChange={(event) =>
                setCreateForm({ ...createForm, thesis: event.target.value })
              }
              maxLength={1000}
              rows={2}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label
              htmlFor="decision-expectation"
              className="block text-xs font-medium text-slate-600"
            >
              Beklenti (opsiyonel)
            </label>
            <textarea
              id="decision-expectation"
              value={createForm.expectation}
              onChange={(event) =>
                setCreateForm({ ...createForm, expectation: event.target.value })
              }
              maxLength={1000}
              rows={2}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label
              htmlFor="decision-review-date"
              className="block text-xs font-medium text-slate-600"
            >
              Gözden Geçirme Tarihi (opsiyonel)
            </label>
            <input
              id="decision-review-date"
              type="date"
              value={createForm.review_date}
              onChange={(event) =>
                setCreateForm({ ...createForm, review_date: event.target.value })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div className="flex flex-wrap gap-2 sm:col-span-2">
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-60"
            >
              Kararı Kaydet
            </button>
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
            >
              Vazgeç
            </button>
          </div>
        </form>
      ) : null}
      {createError ? (
        <p role="alert" className="mt-2 text-xs text-red-700">
          {createError}
        </p>
      ) : null}

      {decisions.length === 0 ? (
        <p
          data-testid="decisions-empty-state"
          className="mt-4 rounded-lg bg-slate-50 px-3 py-3 text-sm text-slate-600"
        >
          Henüz karar kaydı yok. İsterseniz bir pozisyon veya portföy kararı için gerekçe
          ekleyebilirsiniz.
        </p>
      ) : (
        <ul className="mt-4 space-y-3">
          {decisions.map((decision) => {
            const isOpen = decision.status === "open";
            const isEditing = editingId === decision.id;
            const isClosing = closingId === decision.id;
            const isExpanded = expandedId === decision.id;
            return (
              <li
                key={decision.id}
                data-testid={`decision-row-${decision.id}`}
                className="rounded-lg border border-slate-200 p-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-slate-900">
                      {decision.target_label}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {DECISION_STATUS_LABELS[decision.status] ?? decision.status} · Sürüm{" "}
                      {decision.version_no}
                      {decision.review_date
                        ? ` · Gözden geçirme: ${decision.review_date}`
                        : " · Gözden geçirme tarihi yok"}
                    </p>
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                      isOpen
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-slate-200 text-slate-700"
                    }`}
                  >
                    {DECISION_STATUS_LABELS[decision.status] ?? decision.status}
                  </span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm text-slate-800">
                  {decision.thesis}
                </p>
                {decision.expectation ? (
                  <p className="mt-1 whitespace-pre-wrap text-xs text-slate-600">
                    Beklenti: {decision.expectation}
                  </p>
                ) : null}

                <div className="mt-3 flex flex-wrap gap-2">
                  {isOpen ? (
                    <>
                      <button
                        type="button"
                        onClick={() => startEdit(decision)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Görüşü Güncelle
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setClosingId(decision.id);
                          setCloseReason("");
                          setCloseError(null);
                          setEditingId(null);
                        }}
                        className="rounded-md border border-amber-300 bg-white px-2.5 py-1 text-xs font-medium text-amber-800 hover:bg-amber-50"
                      >
                        Kapat
                      </button>
                    </>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setExpandedId(isExpanded ? null : decision.id)}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                  >
                    {isExpanded ? "Geçmişi Gizle" : "Geçmişi Göster"}
                  </button>
                </div>

                {isEditing && editForm ? (
                  <form
                    onSubmit={(event) => void handleUpdate(event)}
                    className="mt-3 grid gap-3 rounded-md bg-slate-50 p-3 sm:grid-cols-2"
                  >
                    <div className="sm:col-span-2">
                      <label
                        htmlFor={`decision-edit-thesis-${decision.id}`}
                        className="block text-xs font-medium text-slate-600"
                      >
                        Gerekçe
                      </label>
                      <textarea
                        id={`decision-edit-thesis-${decision.id}`}
                        value={editForm.thesis}
                        onChange={(event) =>
                          setEditForm({ ...editForm, thesis: event.target.value })
                        }
                        maxLength={1000}
                        rows={2}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor={`decision-edit-expectation-${decision.id}`}
                        className="block text-xs font-medium text-slate-600"
                      >
                        Beklenti
                      </label>
                      <textarea
                        id={`decision-edit-expectation-${decision.id}`}
                        value={editForm.expectation}
                        onChange={(event) =>
                          setEditForm({ ...editForm, expectation: event.target.value })
                        }
                        maxLength={1000}
                        rows={2}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor={`decision-edit-date-${decision.id}`}
                        className="block text-xs font-medium text-slate-600"
                      >
                        Gözden Geçirme Tarihi
                      </label>
                      <input
                        id={`decision-edit-date-${decision.id}`}
                        type="date"
                        value={editForm.review_date}
                        onChange={(event) =>
                          setEditForm({ ...editForm, review_date: event.target.value })
                        }
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor={`decision-edit-type-${decision.id}`}
                        className="block text-xs font-medium text-slate-600"
                      >
                        Değişiklik Türü
                      </label>
                      <select
                        id={`decision-edit-type-${decision.id}`}
                        value={editForm.change_type}
                        onChange={(event) =>
                          setEditForm({
                            ...editForm,
                            change_type: event.target.value as DecisionChangeType,
                          })
                        }
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                      >
                        <option value="updated">Güncelleme</option>
                        <option value="view_changed">Görüş değişti</option>
                      </select>
                    </div>
                    <div>
                      <label
                        htmlFor={`decision-edit-reason-${decision.id}`}
                        className="block text-xs font-medium text-slate-600"
                      >
                        Değişiklik Nedeni (zorunlu)
                      </label>
                      <input
                        id={`decision-edit-reason-${decision.id}`}
                        value={editForm.change_reason}
                        onChange={(event) =>
                          setEditForm({ ...editForm, change_reason: event.target.value })
                        }
                        maxLength={1000}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
                      />
                    </div>
                    <div className="flex flex-wrap gap-2 sm:col-span-2">
                      <button
                        type="submit"
                        disabled={updateMutation.isPending}
                        className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-60"
                      >
                        Değişikliği Kaydet
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingId(null);
                          setEditForm(null);
                        }}
                        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Vazgeç
                      </button>
                    </div>
                  </form>
                ) : null}
                {isEditing && editError ? (
                  <p role="alert" className="mt-2 text-xs text-red-700">
                    {editError}
                  </p>
                ) : null}

                {isClosing ? (
                  <form
                    onSubmit={(event) => void handleClose(event)}
                    className="mt-3 rounded-md bg-amber-50 p-3"
                  >
                    <label
                      htmlFor={`decision-close-reason-${decision.id}`}
                      className="block text-xs font-medium text-amber-900"
                    >
                      Kapatma Nedeni (opsiyonel)
                    </label>
                    <input
                      id={`decision-close-reason-${decision.id}`}
                      value={closeReason}
                      onChange={(event) => setCloseReason(event.target.value)}
                      maxLength={1000}
                      className="mt-1 w-full rounded-md border border-amber-300 bg-white px-2.5 py-1.5 text-sm"
                    />
                    <p className="mt-2 text-xs text-amber-800">
                      Kapatılan karar yeniden açılamaz; aynı varlık için yeni bir karar kaydı
                      oluşturabilirsiniz.
                    </p>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        type="submit"
                        disabled={closeMutation.isPending}
                        className="rounded-md bg-amber-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-800 disabled:opacity-60"
                      >
                        Kapatmayı Onayla
                      </button>
                      <button
                        type="button"
                        onClick={() => setClosingId(null)}
                        className="rounded-md border border-amber-300 bg-white px-3 py-1.5 text-sm font-medium text-amber-900 hover:bg-amber-100"
                      >
                        Vazgeç
                      </button>
                    </div>
                  </form>
                ) : null}
                {isClosing && closeError ? (
                  <p role="alert" className="mt-2 text-xs text-red-700">
                    {closeError}
                  </p>
                ) : null}

                {isExpanded ? (
                  <div className="mt-3 rounded-md bg-slate-50 p-3">
                    <p className="text-xs font-semibold text-slate-700">Revizyon Geçmişi</p>
                    {detailQuery.isLoading ? (
                      <p className="mt-2 text-xs text-slate-500">Geçmiş yükleniyor...</p>
                    ) : detailQuery.isError ? (
                      <p role="alert" className="mt-2 text-xs text-red-700">
                        {investorErrorMessage(detailQuery.error)}
                      </p>
                    ) : detailQuery.data ? (
                      <ol className="mt-2 space-y-2">
                        {detailQuery.data.revisions.map((revision) => (
                          <li
                            key={revision.id}
                            data-testid={`decision-revision-${revision.id}`}
                            className="rounded-md border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700"
                          >
                            <p className="font-medium text-slate-800">
                              Sürüm {revision.version_no} ·{" "}
                              {DECISION_CHANGE_TYPE_LABELS[revision.change_type] ??
                                revision.change_type}
                              {revision.created_at
                                ? ` · ${formatIsoDateTime(revision.created_at) ?? revision.created_at}`
                                : ""}
                            </p>
                            <p className="mt-1 whitespace-pre-wrap">Gerekçe: {revision.thesis}</p>
                            {revision.expectation ? (
                              <p className="mt-1 whitespace-pre-wrap">
                                Beklenti: {revision.expectation}
                              </p>
                            ) : null}
                            {revision.review_date ? (
                              <p className="mt-1">Gözden geçirme: {revision.review_date}</p>
                            ) : null}
                            {revision.change_reason ? (
                              <p className="mt-1">Değişiklik nedeni: {revision.change_reason}</p>
                            ) : null}
                          </li>
                        ))}
                      </ol>
                    ) : null}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
