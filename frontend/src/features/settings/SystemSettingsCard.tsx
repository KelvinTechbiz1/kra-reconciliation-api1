"use client";

import { useState, useEffect } from "react";
import { BaseAmountPolicy, PurchaseCUField, SAPFieldLevel, SystemSettings, UnmappedVatPolicy } from "@/types/settings";
import { fetchWithAuth } from "@/lib/api";
import { getApiErrorMessage } from "@/lib/errors";
import { useToast } from "@/components/ToastProvider";
import {
  Sliders,
  AlertTriangle,
  FileCheck,
  Percent,
  Layers,
  Save,
  Loader2,
  CheckCircle2,
  ShieldAlert,
  Receipt,
} from "lucide-react";

interface SystemSettingsCardProps {
  settings: SystemSettings;
  selectedCompanyId?: number | null;
  onSaved: () => void;
}

export function SystemSettingsCard({ settings, selectedCompanyId, onSaved }: SystemSettingsCardProps) {
  const [amountTolerance, setAmountTolerance] = useState(settings.amount_tolerance);
  const [baseAmountPolicy, setBaseAmountPolicy] = useState<BaseAmountPolicy>(
    settings.base_amount_policy
  );
  const [unmappedVatPolicy, setUnmappedVatPolicy] = useState<UnmappedVatPolicy>(
    settings.unmapped_vat_policy
  );
  const [salesCuSource, setSalesCuSource] = useState<string>(
    settings.sales_cu_source || "U_CUINV"
  );
  const [purchaseCuSource, setPurchaseCuSource] = useState<string>(
    settings.purchase_cu_source || "U_CUINV"
  );

  const [compareAmount, setCompareAmount] = useState(settings.compare_amount !== false);
  const [compareVat, setCompareVat] = useState(settings.compare_vat !== false);
  const [comparePin, setComparePin] = useState(settings.compare_pin !== false);
  const [compareName, setCompareName] = useState(Boolean(settings.compare_partner_name));
  const [compareDate, setCompareDate] = useState(Boolean(settings.compare_date));
  const [dateToleranceDays, setDateToleranceDays] = useState(String(settings.date_tolerance_days ?? 3));

  const [useCustomPurchaseFields, setUseCustomPurchaseFields] = useState(
    Boolean(settings.purchase_vat_field || settings.purchase_amount_field)
  );
  const [purchaseVatField, setPurchaseVatField] = useState(settings.purchase_vat_field || "");
  const [purchaseVatLevel, setPurchaseVatLevel] = useState<SAPFieldLevel>(settings.purchase_vat_field_level || "line");
  const [purchaseAmountField, setPurchaseAmountField] = useState(settings.purchase_amount_field || "");
  const [purchaseAmountLevel, setPurchaseAmountLevel] = useState<SAPFieldLevel>(
    settings.purchase_amount_field_level || "line"
  );

  useEffect(() => {
    setUseCustomPurchaseFields(Boolean(settings.purchase_vat_field || settings.purchase_amount_field));
    setPurchaseVatField(settings.purchase_vat_field || "");
    setPurchaseVatLevel(settings.purchase_vat_field_level || "line");
    setPurchaseAmountField(settings.purchase_amount_field || "");
    setPurchaseAmountLevel(settings.purchase_amount_field_level || "line");
    setAmountTolerance(settings.amount_tolerance);
    setBaseAmountPolicy(settings.base_amount_policy);
    setUnmappedVatPolicy(settings.unmapped_vat_policy);
    setSalesCuSource(settings.sales_cu_source || "U_CUINV");
    setPurchaseCuSource(settings.purchase_cu_source || "U_CUINV");
    setCompareAmount(settings.compare_amount !== false);
    setCompareVat(settings.compare_vat !== false);
    setComparePin(settings.compare_pin !== false);
    setCompareName(Boolean(settings.compare_partner_name));
    setCompareDate(Boolean(settings.compare_date));
    setDateToleranceDays(String(settings.date_tolerance_days ?? 3));
  }, [settings]);

  const [saving, setSaving] = useState(false);
  const { notify } = useToast();

  const numericTolerance = parseFloat(amountTolerance) || 0;
  const showToleranceWarning = numericTolerance > 1000.0;

  const handleSaveSystemSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);

    try {
      const payload = {
        amount_tolerance: amountTolerance,
        base_amount_policy: baseAmountPolicy,
        unmapped_vat_policy: unmappedVatPolicy,
        compare_amount: compareAmount,
        compare_vat: compareVat,
        compare_pin: comparePin,
        compare_partner_name: compareName,
        compare_date: compareDate,
        date_tolerance_days: Math.min(31, Math.max(0, parseInt(dateToleranceDays, 10) || 0)),
        sales_cu_source: salesCuSource,
        purchase_cu_source: purchaseCuSource,
        // Blank or switched off means the standard SAP fields.
        purchase_vat_field: useCustomPurchaseFields ? purchaseVatField.trim() || null : null,
        purchase_vat_field_level: purchaseVatLevel,
        purchase_amount_field: useCustomPurchaseFields ? purchaseAmountField.trim() || null : null,
        purchase_amount_field_level: purchaseAmountLevel,
        version: settings.version,
      };

      const url = `/settings/system-settings${selectedCompanyId ? `?company_id=${selectedCompanyId}` : ""}`;
      const res = await fetchWithAuth(url, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (res.status === 409) {
        const errData = await res.json().catch(() => null);
        throw new Error(getApiErrorMessage(errData, "Optimistic lock conflict: Settings modified by another administrator."));
      }

      if (!res.ok) {
        const errData = await res.json().catch(() => null);
        throw new Error(getApiErrorMessage(errData, "Failed to update system settings."));
      }

      notify("Operational reconciliation rules updated successfully!", "success");
      onSaved();
    } catch (err: unknown) {
      const msg = getApiErrorMessage(err, "An error occurred while saving system settings.");
      notify(msg, "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden transition-all">
      {/* Header */}
      <div className="px-6 py-5 border-b border-slate-200 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="p-2 bg-slate-50 rounded-lg border border-slate-200">
            <Sliders className="w-5 h-5 text-slate-500" />
          </div>
          <div>
            <h2 className="text-base font-bold text-slate-900">
              Operational Reconciliation Rules
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Configure amount variances, zero-amount handling, missing CU flags, and ingestion filters.
            </p>
          </div>
        </div>
      </div>

      <form onSubmit={handleSaveSystemSettings} className="p-6 space-y-6">
        {/* Amount Tolerance Card */}
        <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 space-y-3">
          <div className="flex items-center justify-between">
            <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
              <Percent className="w-3.5 h-3.5 text-slate-500" />
              Maximum Amount Tolerance (KES)
            </label>
            <span className="text-xs font-mono font-bold text-slate-900">
              KES {numericTolerance.toLocaleString("en-KE", { minimumFractionDigits: 2 })}
            </span>
          </div>

          <input
            type="number"
            step="0.01"
            min="0"
            max="1000000"
            value={amountTolerance}
            onChange={(e) => setAmountTolerance(e.target.value)}
            required
            className="w-full px-3.5 py-2.5 h-10 rounded-lg border border-slate-200 bg-white text-slate-900 text-sm font-mono transition-colors focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734]"
          />

          {showToleranceWarning && (
            <div className="p-3 bg-amber-50 border border-amber-200 rounded-lg text-amber-900 text-xs flex items-center gap-2.5">
              <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
              <div>
                <strong>High Tolerance Warning:</strong> Variance above KES 1,000.00 will automatically mark invoices as MATCHED despite substantial financial discrepancy.
              </div>
            </div>
          )}
        </div>

        {/* Which checks decide a paired invoice's status */}
        <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 space-y-3">
          <div className="border-b border-slate-200/80 pb-2.5">
            <h3 className="text-xs font-bold text-slate-800 uppercase tracking-wider flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5 text-slate-500" />
              What to Compare
            </h3>
            <p className="text-[11px] text-slate-500 mt-1">
              Invoices are always paired by CU Number. Choose which other differences mark a paired invoice as a
              mismatch. Values are still shown side by side when a check is off.
            </p>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            <CompareToggle label="CU Number" hint="Always compared" checked disabled />
            <CompareToggle
              label="Total (Base Amount)"
              hint="Sum of amounts excluding VAT, within the tolerance above"
              checked={compareAmount}
              onChange={setCompareAmount}
            />
            <CompareToggle
              label="VAT Breakdown"
              hint="Amount under each VAT rate (16%, 8%, 0%, exempt)"
              checked={compareVat}
              onChange={setCompareVat}
            />
            <CompareToggle
              label="KRA PIN"
              hint="Customer or supplier PIN"
              checked={comparePin}
              onChange={setComparePin}
            />
            <CompareToggle
              label="Customer / Supplier Name"
              hint="Similar names count as a match; skipped when either side has no name"
              checked={compareName}
              onChange={setCompareName}
            />
            <CompareToggle
              label="Invoice Date"
              hint="SAP and KRA dates within the allowed number of days"
              checked={compareDate}
              onChange={setCompareDate}
            />
          </div>
          {compareDate && (
            <div className="flex items-center gap-2.5 text-sm text-slate-700">
              <label htmlFor="date-tolerance-days">Allowed date difference (days)</label>
              <input
                id="date-tolerance-days"
                type="number"
                min="0"
                max="31"
                step="1"
                value={dateToleranceDays}
                onChange={(e) => setDateToleranceDays(e.target.value)}
                className="w-20 px-2.5 py-1.5 h-9 rounded-lg border border-slate-200 bg-white text-slate-900 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734]"
              />
            </div>
          )}
        </div>

        {/* Policies Selector */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
              <Layers className="w-3.5 h-3.5 text-slate-500" />
              Base Amount Discrepancy Policy
            </label>
            <select
              value={baseAmountPolicy}
              onChange={(e) => setBaseAmountPolicy(e.target.value as BaseAmountPolicy)}
              className="w-full px-3.5 py-2.5 h-10 rounded-lg border border-slate-200 bg-white text-slate-800 text-sm transition-colors focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734] font-medium cursor-pointer"
            >
              <option value="allow">Allow All Amounts (Includes Negative & Zero - Default)</option>
              <option value="skip">Skip Zero Amounts (0.00)</option>
              <option value="reject">Reject Reconciliation Session on Zero Amount</option>
            </select>
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
              <FileCheck className="w-3.5 h-3.5 text-slate-500" />
              Unmapped VAT Tax Code Policy
            </label>
              <select
                value={unmappedVatPolicy}
                onChange={(e) => setUnmappedVatPolicy(e.target.value as UnmappedVatPolicy)}
                className="w-full px-3.5 py-2.5 h-10 rounded-lg border border-slate-200 bg-white text-slate-800 text-sm transition-colors focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734] font-medium cursor-pointer"
              >
                <option value="needs_review">Mark for Audit Review (NEEDS_REVIEW)</option>
                <option value="reject_invoice">Reject Specific Invoice Immediately</option>
              </select>
          </div>
        </div>

        {/* CU Number Field Sources (Sales & Purchases) */}
        <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-200/80 pb-2.5">
            <h3 className="text-xs font-bold text-slate-800 uppercase tracking-wider flex items-center gap-1.5">
              <Layers className="w-3.5 h-3.5 text-slate-500" />
              SAP Control Unit (CU) Field Mapping
            </h3>
            <span className="text-[11px] text-slate-500">
              Type custom SAP UDF name or pick a preset
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
            {/* Sales CU Source */}
            <div className="space-y-2">
              <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
                Sales Invoice CU Field
              </label>
              <div className="relative">
                <input
                  type="text"
                  list="sales-cu-preset-list"
                  value={salesCuSource}
                  onChange={(e) => setSalesCuSource(e.target.value)}
                  placeholder="e.g. U_CUINV, NumAtCard, Comments"
                  required
                  className="w-full px-3.5 py-2 h-9 rounded-lg border border-slate-200 bg-white text-slate-900 text-sm font-mono transition-colors focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734]"
                />
                <datalist id="sales-cu-preset-list">
                  <option value="U_CUINV">KRA (U_CUINV)</option>
                  <option value="NumAtCard">Customer Ref (NumAtCard)</option>
                  <option value="Comments">Comments</option>
                  <option value="JournalMemo">Journal Memo</option>
                  <option value="Reference1">Ref 1</option>
                </datalist>
              </div>
              <div className="flex flex-wrap gap-1 pt-0.5">
                {["U_CUINV", "NumAtCard", "Comments", "JournalMemo", "Reference1"].map((field) => (
                  <button
                    key={field}
                    type="button"
                    onClick={() => setSalesCuSource(field)}
                    className={`px-2 py-0.5 text-[11px] font-mono rounded border transition-colors ${
                      salesCuSource === field
                        ? "bg-[#0e1734] text-white border-[#0e1734]"
                        : "bg-white text-slate-600 border-slate-200 hover:bg-slate-100"
                    }`}
                  >
                    {field}
                  </button>
                ))}
              </div>
              <span className="text-[11px] text-slate-500 block">
                SAP field holding the Control Unit number on Sales Invoices.
              </span>
            </div>

            {/* Purchase CU Source */}
            <div className="space-y-2">
              <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
                Purchase Invoice CU Field
              </label>
              <div className="relative">
                <input
                  type="text"
                  list="purchase-cu-preset-list"
                  value={purchaseCuSource}
                  onChange={(e) => setPurchaseCuSource(e.target.value)}
                  placeholder="e.g. U_CUINV, NumAtCard, Comments"
                  required
                  className="w-full px-3.5 py-2 h-9 rounded-lg border border-slate-200 bg-white text-slate-900 text-sm font-mono transition-colors focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734]"
                />
                <datalist id="purchase-cu-preset-list">
                  <option value="U_CUINV">KRA (U_CUINV)</option>
                  <option value="NumAtCard">Vendor Ref (NumAtCard)</option>
                  <option value="Comments">Comments</option>
                  <option value="JournalMemo">Journal Memo</option>
                  <option value="Reference1">Ref 1</option>
                </datalist>
              </div>
              <div className="flex flex-wrap gap-1 pt-0.5">
                {["U_CUINV", "NumAtCard", "Comments", "JournalMemo", "Reference1"].map((field) => (
                  <button
                    key={field}
                    type="button"
                    onClick={() => setPurchaseCuSource(field)}
                    className={`px-2 py-0.5 text-[11px] font-mono rounded border transition-colors ${
                      purchaseCuSource === field
                        ? "bg-[#0e1734] text-white border-[#0e1734]"
                        : "bg-white text-slate-600 border-slate-200 hover:bg-slate-100"
                    }`}
                  >
                    {field}
                  </button>
                ))}
              </div>
              <span className="text-[11px] text-slate-500 block">
                SAP field holding the Control Unit number on Purchase Invoices.
              </span>
            </div>
          </div>
        </div>

        {/* Purchase Invoice comparison fields */}
        <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-200/80 pb-2.5">
            <h3 className="text-xs font-bold text-slate-800 uppercase tracking-wider flex items-center gap-1.5">
              <Receipt className="w-3.5 h-3.5 text-slate-500" />
              Purchase Invoice Comparison Fields
            </h3>
            <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-[11px] font-medium">
              {[
                { value: false, label: "Standard SAP fields" },
                { value: true, label: "Custom fields" },
              ].map((opt) => (
                <button
                  key={opt.label}
                  type="button"
                  onClick={() => setUseCustomPurchaseFields(opt.value)}
                  className={`px-2.5 py-1 rounded-md transition-colors cursor-pointer ${
                    useCustomPurchaseFields === opt.value
                      ? "bg-[#0e1734] text-white"
                      : "text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {!useCustomPurchaseFields ? (
            <p className="text-[11px] text-slate-500">
              VAT code from <span className="font-mono">TaxPercentagePerRow</span> /{" "}
              <span className="font-mono">VatGroup</span> and Base Amount from{" "}
              <span className="font-mono">LineTotal</span> on each document line.
            </p>
          ) : (
            <>
              <p className="text-[11px] text-slate-500">
                Use this when purchases are booked in SAP differently from the supplier&apos;s invoice, e.g. as
                zero-rated with the VAT-inclusive amount, and UDFs hold the real VAT code and the amount excluding
                VAT. Leave a field blank to keep its standard SAP field. Documents where a configured field is empty
                use the standard fields.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                <PurchaseFieldInput
                  label="VAT Code Field"
                  placeholder="e.g. U_Taxable"
                  hint="Codes are resolved through VAT Mappings; a rate such as 16 or 16% is also accepted."
                  field={purchaseVatField}
                  onFieldChange={setPurchaseVatField}
                  level={purchaseVatLevel}
                  onLevelChange={setPurchaseVatLevel}
                />
                <PurchaseFieldInput
                  label="Base Amount Field"
                  placeholder="e.g. U_ExcVat"
                  hint="Compared with KRA's taxable value, so it should exclude VAT."
                  field={purchaseAmountField}
                  onFieldChange={setPurchaseAmountField}
                  level={purchaseAmountLevel}
                  onLevelChange={setPurchaseAmountLevel}
                />
              </div>
              {purchaseAmountLevel === "header" && purchaseAmountField.trim() && purchaseVatLevel === "line" && (
                <p className="text-[11px] text-slate-500">
                  A header-level Base Amount is assigned to the VAT code its lines share. Documents whose lines have
                  different VAT codes use the standard SAP fields.
                </p>
              )}
            </>
          )}
        </div>

        {/* Action Button */}
        <div className="pt-4 border-t border-slate-200 flex justify-end">
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-2 px-5 py-2.5 bg-[#0e1734] hover:bg-[#16224c] active:bg-[#080d21] text-white rounded-lg text-sm font-semibold shadow-sm transition-all duration-150 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
            Save Operational Rules
          </button>
        </div>
      </form>
    </div>
  );
}

interface CompareToggleProps {
  label: string;
  hint: string;
  checked: boolean;
  disabled?: boolean;
  onChange?: (value: boolean) => void;
}

function CompareToggle({ label, hint, checked, disabled, onChange }: CompareToggleProps) {
  return (
    <label
      className={`flex items-start gap-2.5 p-2.5 rounded-lg border border-slate-200 bg-white ${
        disabled ? "opacity-70 cursor-not-allowed" : "cursor-pointer hover:border-slate-300"
      }`}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange?.(e.target.checked)}
        className="mt-0.5 h-4 w-4 accent-[#0e1734]"
      />
      <span>
        <span className="block text-sm font-medium text-slate-800">{label}</span>
        <span className="block text-[11px] text-slate-500">{hint}</span>
      </span>
    </label>
  );
}

interface PurchaseFieldInputProps {
  label: string;
  placeholder: string;
  hint: string;
  field: string;
  onFieldChange: (value: string) => void;
  level: SAPFieldLevel;
  onLevelChange: (level: SAPFieldLevel) => void;
}

function PurchaseFieldInput({
  label,
  placeholder,
  hint,
  field,
  onFieldChange,
  level,
  onLevelChange,
}: PurchaseFieldInputProps) {
  return (
    <div className="space-y-2">
      <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
        {label}
      </label>
      <div className="flex gap-2">
        <input
          type="text"
          value={field}
          onChange={(e) => onFieldChange(e.target.value)}
          placeholder={placeholder}
          pattern="[A-Za-z][A-Za-z0-9_]{0,49}"
          title="Letters, digits and underscores, starting with a letter"
          className="flex-1 min-w-0 px-3.5 py-2 h-9 rounded-lg border border-slate-200 bg-white text-slate-900 text-sm font-mono transition-colors focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734]"
        />
        <select
          value={level}
          onChange={(e) => onLevelChange(e.target.value as SAPFieldLevel)}
          aria-label={`${label} level`}
          className="px-2.5 h-9 rounded-lg border border-slate-200 bg-white text-slate-800 text-xs font-medium cursor-pointer focus:outline-none focus:ring-2 focus:ring-[#0e1734]/20 focus:border-[#0e1734]"
        >
          <option value="line">Line level</option>
          <option value="header">Header level</option>
        </select>
      </div>
      <span className="text-[11px] text-slate-500 block">{hint}</span>
    </div>
  );
}
