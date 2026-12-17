import CustomerExtraStopsQuestion, {type ExtraStopsOption} from './CustomerExtraStopsQuestion';
import CustomerElevatorQuestion, { type ElevatorOption } from './CustomerElevatorQuestion';
import CustomerLongCarryQuestion, { type CarryOption } from './CustomerLongCarryQuestion';
import CustomerStairsQuestion, { type StairsOption } from './CustomerStairsQuestion';
import CustomerStorageQuestion, { type StorageOption } from './CustomerStorageQuestion';
import { CUSTOMER_SESSION_EXPIRED, customerSessionActive, expireCustomerSession, loadCustomerSession, registerCustomerSession } from './customerSession';
﻿import CustomerAddressInput from "./CustomerAddressInput";
import type { SelectedAddress } from "./googlePlaces";
import CustomerItemQuestions, { type ItemQuestion } from "./CustomerItemQuestions";
import { groupTerms, needsTermAnswer, requiredQuestionTarget } from './customerQuestionNavigation';
import QuestionReferenceImages from "./QuestionReferenceImages";
import { savedPhotos, storePhoto, removePhoto } from './photoDrafts';
import ManualInventoryModal, { type InventoryTotals } from "./ManualInventoryModal";
import Signing, { type SignResult } from './Signing';
import EstimateViewer, { type PriceSheet, type SignatureRemoved } from './EstimateViewer';
import InventoryViewer from './InventoryViewer';
import BillOfLadingViewer from './BillOfLadingViewer';
import type { EditableReportFile } from "./ReportFileList";
import ReportFileGallery from "./ReportFileGallery";
import ReportHistory, { type ReportRun, type SignedBillOfLading } from "./ReportHistory";
import CustomerPackingOptions, { type PackingPackage, type PackingSelection } from "./CustomerPackingOptions";
import MeetingTimePicker from "./MeetingTimePicker";
import { useCustomerUpdates } from './useCustomerUpdates';
import CustomerChangeBubbles, { SIGNATURE_CHANGES, type MoveChange } from './CustomerChangeBubbles';
import { browserDrivingMeters, browserPricingLocation } from './googlePlaces';
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { readCustomerBootstrap } from './customerBootstrap';
import { useParams } from "react-router-dom";
import { API_BASE } from "./apiConfig";
import RepDiscounts, { type DiscountResult } from './RepDiscounts';
import SectionDiscount, { type SectionDiscountRule } from './SectionDiscount';
import "./CustomerMovePage.css";
import MoveAssistant from './moveAssistant/MoveAssistant';
import { assistantConfig } from './moveAssistant/assistantClient';
import type { AssistantStep, BotAction, PageScreen } from './moveAssistant/assistantTypes';

type LinkSms = { sent_at: string; phone_last4: string };
type LinkEmail = { sent_at: string; email_hint: string };
type Shuttle = { automatic: boolean; answer: boolean | null; unknown?: boolean; revision: string; required: boolean; question: string; rate: number; total: number; cubic_feet: number; inventory_cubic_feet: number; minimum_cubic_feet: number };
// What saving one answer returns: only the data that answer changed.
type PricingDelta = {
  price?: string | null;
  // The tabs of the lines this answer touched, and every tab's discount now.
  fee_tabs?: Record<string, string>;
  tab_discounts?: Record<string, SectionDiscountRule>;
  charges?: NonNullable<NonNullable<Details['estimate']>['charges']>;
  options: Partial<Details>;
  unanswered: string[];
  unanswered_scope: string[];
  // Item answers also return the questions, and the volume when what ships changed.
  item_questions?: Details['item_questions'];
  cuft?: number | null;
};
type Details = {
  // Each price line's tab (by line id), from the server: the page groups its lines by these, as the PDFs do.
  fee_tabs?: Record<string, string>;
  // The rep's discount on each tab (by tab), with the amount it takes off.
  tab_discounts?: Record<string, SectionDiscountRule>;
  extra_stops?: ExtraStopsOption | null;
  elevator?: ElevatorOption | null;
  long_carry?: CarryOption | null;
  stairs?: StairsOption | null;
  storage?: StorageOption | null;
  shuttle?: Shuttle | null;
  google_maps_browser_key?: string;

  item_questions?: ItemQuestion[];
  link_sms?: LinkSms | null;
  link_email?: LinkEmail | null;
  // Pickup and delivery not picked from Google's suggestions (unsigned estimates): the customer picks them first.
  unpicked?: ('pickup' | 'delivery')[];
  report_history?: ReportRun[];
  signature_status?: 'unsigned' | 'signed' | 'changed';
  // Rep pages only: the estimate is signed.
  work_order_available?: boolean;
  // The payments entered in the CRM, each with its confirmation number (none on earlier ones).
  payments?: { id: string; amount: number; paid_at: string; method: string; confirmation_number: string }[];  // Once the estimate is signed and the company has a Bill of Lading: whether it is signed.
  bill_of_lading?: { signed: boolean } | null;
  // Customers only: the price sheet's named discounts they can pick for the transportation subtotal, and their pick.
  discount_choices?: { options: { title: string; type: 'amount' | 'percent' | 'rate'; value: number }[]; selected: string | null } | null;
  signature_requires_resign?: boolean;
  // Rep pages: the job's price sheet (an earlier version when the job keeps it), opened in the CRM.
  price_sheet?: PriceSheet | null;
  // Changes were made after the estimate was signed. It stays signed: only a person removes a signature.
  signature_changed?: boolean;
  estimate_needs_update?: boolean;
  new_file_count?: number;
  editable_files?: EditableReportFile[];
  files_changed?: boolean;
  packing_package: PackingPackage | null;
  packing_items: { id: string; name: string; label: string; price: number; selected: boolean; selected_service: string | null; services: { kind: 'packing' | 'crating'; price: number }[] }[];
  packing_saved: boolean;
  unanswered_questions?: string[];
  pricing_error?: string;
  pricing_required?: boolean;
  name: string;
  phone: string;
  email: string;
  // Extra phones and emails beside the main ones.
  contacts?: { id: string; kind: 'phone' | 'email'; value: string }[];
  move_date: string;
  // The pickup window's last day; empty: the pickup date alone.
  pickup_window_end?: string;
  pickup: string;
  delivery: string;
  company: string;
  company_details?: {
    logo?: string;
    name: string;
    phone: string;
    office_address: string;
  };
  stops: { address: string; type: string | null }[];
  estimate: {
    minimum_cuft?: number | null;
    price: string;
    cuft: string;
    charges?: { id?: string; pending?: boolean; name: string; description: string; total: number; subtotal?: number; discount_amount?: number; discount_percent?: number }[];
  } | null;
  spark?: { id: string; status: string; source?: string; shareUrl?: string; cuft?: number; update_error?: string } | null;
  walkthrough: { status: string; availability: string; scheduled_at: string | null; timezone: string } | null;
  participant_url: string;
  files: { id: string; name: string; size: number; content_type?: string }[];
};
type CompanyHeaderDetails = { logo?: string; name: string; phone: string; office_address: string };
// The company's header: on the verification screen (from verify-options) and on the move page, the same.
function CompanyHeader({details, fallbackName}: {details?: CompanyHeaderDetails; fallbackName?: string}) {
  return (
    <header className="cm-company-header">
      <div className="cm-company-header-left">
        <div className="cm-company-logo-placeholder" style={details?.logo ? { border: 0, background: "transparent", overflow: "hidden", flexShrink: 0 } : undefined}>
          {details?.logo ? <img src={details.logo} alt={`${details.name} logo`} style={{ width: "100%", height: "100%", objectFit: "cover" }} /> : <span>LOGO</span>}
        </div>
        <div>
          <span className="cm-company-welcome">Welcome to</span>
          <h2 className="cm-company-name">{details?.name || fallbackName || 'Your Moving Team'}</h2>
        </div>
      </div>
      {(details?.phone || details?.office_address) && (
        <div className="cm-company-header-right">
          {details.phone && (
            <a className="cm-company-phone" href={`tel:${details.phone}`}>
              📞 {details.phone}
            </a>
          )}
          {details.office_address && (
            <span className="cm-company-address">
              📍 {details.office_address}
            </span>
          )}
        </div>
      )}
    </header>
  );
}
function CompletionIcon({complete, label}: {complete: boolean; label: string}) {
  return <svg className={`cm-completion-icon ${complete ? 'is-complete' : 'needs-attention'}`} width="20" height="20" viewBox="0 0 24 24" role="img" aria-label={label}><title>{label}</title><circle cx="12" cy="12" r="11" fill="currentColor"/>{complete ? <path d="m7 12 3 3 7-7" fill="none" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/> : <><path d="M12 6v7" stroke="white" strokeWidth="2" strokeLinecap="round"/><circle cx="12" cy="17" r="1.2" fill="white"/></>}</svg>;
}
const emptyDetails = (): Details => ({name:'', phone:'', email:'', move_date:'', pickup:'', delivery:'', company:'', stops:[], estimate:null, packing_package:null, packing_items:[], packing_saved:false, walkthrough:null, participant_url:'', files:[]});
// 'estimate' is the saved price alone, so it shows before the pricing section's work finishes.
const pageSections = ['move', 'inventory', 'media', 'volume', 'estimate', 'pricing'] as const;
// Changes on another page that change the open estimate: it then shows the estimate to sign now.
const ESTIMATE_CHANGES = new Set(['estimate_approved', 'estimate_updated', 'packing_changed', 'discount_chosen', 'discounts_changed',
  'details_updated', 'inventory_updated', 'item_questions_answered', 'inventory_report_chosen']);
// Changes on another page that change the open Bill of Lading: it then loads again.
const BILL_OF_LADING_CHANGES = new Set(['bill_of_lading_signed', 'estimate_signed', 'estimate_signature_cancelled']);
type PageSection = typeof pageSections[number];
type SectionState = { loading: boolean; error: string; ready: boolean };
const initialSections = () => Object.fromEntries(pageSections.map(key => [key, {loading:true, error:'', ready:false}])) as Record<PageSection, SectionState>;
type Pending = {id:string;file:File;status:string;progress:number;preview?:string;error?:string};
export default function CustomerMovePage() {
  const {accessId}=useParams();
  const [bootstrap] = useState(() => readCustomerBootstrap(accessId));
  const preloadedMove = useRef(!!bootstrap);
  useLayoutEffect(() => {
    document.getElementById('move-first')?.remove();
    document.getElementById('move-first-style')?.remove();
  }, []);
  const [linkSms, setLinkSms] = useState<LinkSms | null>(null);
  const [linkEmail, setLinkEmail] = useState<LinkEmail | null>(null);
  const [repPage, setRepPage] = useState(() => bootstrap?.rep ?? new URLSearchParams(window.location.hash.slice(1)).get('audience') === 'rep');
  const sessionKey = `cm_session_${accessId}${repPage ? '_rep' : ''}`;
  // Whether customers can change their move: the server's one switch (CUSTOMER_CAN_EDIT), read-only until it answers.
  const [customerCanEdit, setCustomerCanEdit] = useState(false);
  const readOnly = !repPage && !customerCanEdit;
  const [key]=useState(()=>bootstrap?.key || new URLSearchParams(window.location.hash.slice(1)).get('key')||'');
  const [session,setSession]=useState(()=>loadCustomerSession(sessionKey));
  useEffect(() => {
    if (!session) return;
    const expire = () => {
      if (sessionStorage.getItem(sessionKey) === session) {
        sessionStorage.removeItem(sessionKey); sessionStorage.removeItem(sessionKey + ':expiresAt');
      }
      setSession(current => current === session ? '' : current);
      setData(undefined); setSent(false); setCode(''); setShowQuestions(false);
      setShowInventoryList(false); setEditingMove(false);
      setError('Please verify your phone or email to continue.');
    };
    const listener = (event: Event) => { if ((event as CustomEvent).detail === session) expire(); };
    const check = () => { customerSessionActive(session); };
    window.addEventListener(CUSTOMER_SESSION_EXPIRED, listener);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    const expiresAt = Number(sessionStorage.getItem(sessionKey + ':expiresAt'));
    const timer = window.setTimeout(() => expireCustomerSession(session), Math.max(0, expiresAt - Date.now()));
    check();
    return () => {
      clearTimeout(timer); window.removeEventListener(CUSTOMER_SESSION_EXPIRED, listener);
      window.removeEventListener('focus', check); document.removeEventListener('visibilitychange', check);
    };
  }, [session, sessionKey]);
  const [options,setOptions]=useState<{channel:string;destination:string;label?:string;contact_id?:string}[]>([]),[channel,setChannel]=useState('');
  // The picked option: its channel and, for an extra phone or email, its id.
  const optionKey=(option:{channel:string;contact_id?:string})=>option.channel+':'+(option.contact_id||'');
  const [code,setCode]=useState(''),[sent,setSent]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
  // Counts verifications asked for again with new contacts (the assistant changed the main phone or email): the options load again.
  const [verifyRound,setVerifyRound]=useState(0);
  const [data,setData]=useState<Details | undefined>(() => ({...emptyDetails(), ...bootstrap?.move})),[files,setFiles]=useState<Pending[]>([]),[availability,setAvailability]=useState(''),[requested,setRequested]=useState(false),[rescheduling,setRescheduling]=useState(false);
  const uploadLock = useRef(false);
  const filePicker = useRef<HTMLInputElement>(null);
  const meetingDialog = useRef<HTMLDialogElement>(null);
  const [photosRestored, setPhotosRestored] = useState(false);
  useEffect(() => {
    let active = true;
    savedPhotos(accessId || '').then(rows => {
      if (!active) return;
      setFiles(rows.map(row => { const preview = row.file.type.startsWith('image/') ? URL.createObjectURL(row.file) : undefined; if (preview) previews.current.push(preview); return { ...row, preview, status: row.file.size ? 'Ready' : 'Empty file', progress: 0 }; }));
      setPhotosRestored(true);
    }).catch(() => { if (active) { setError('Could not restore pending photos on this device.'); setPhotosRestored(true); } });
    return () => { active = false; };
  }, [accessId]);
  useEffect(() => {
    if (photosRestored && data && session && !busy && !uploadLock.current && files.some(file => file.status === 'Ready')) void upload();
  }, [files, photosRestored, data, session, busy]);
  const [editingMove,setEditingMove]=useState(false);
  const [picked,setPicked]=useState<string[]>([]);
  // Google's ID of each picked address: Save looks up that exact place.
  const pickedPlaceIds = useRef<Record<string,string>>({});
  // The customer picks unpicked addresses first, pickup then delivery; no price shows until then.
  const pickAddresses = !readOnly && !!data?.unpicked?.length;
  const promptField = pickAddresses ? data?.unpicked?.find(field => !picked.includes(field)) : undefined;
  const addressDraft = useRef<{ pickup: string; delivery: string; pickup_place: SelectedAddress | null; delivery_place: SelectedAddress | null }>({ pickup: '', delivery: '', pickup_place: null, delivery_place: null });
  const [moveDraft,setMoveDraft]=useState({name:'',phone:'',email:'',move_date:'',pickup_window_end:'',pickup:'',delivery:''});
  const [contactsDraft,setContactsDraft]=useState<{kind:'phone'|'email';value:string}[]>([]);
  const contactsBaseline=useRef('[]');
  const moveBaseline = useRef(moveDraft);
  const [reportState,setReportState]=useState<'idle'|'running'|'done'>('idle');
  const [startingReport, setStartingReport] = useState(false);
  const reportStartPending = useRef(false);
  const [confirmRebuild, setConfirmRebuild] = useState(false);
  const [reportNotice,setReportNotice]=useState('');
  const [resendAt,setResendAt]=useState(0),[clock,setClock]=useState(Date.now());
  const [showQuestions, setShowQuestions] = useState(false);
  const [termsError, setTermsError] = useState('');
  const [termsValidationAttempt, setTermsValidationAttempt] = useState(0);
  const [termsStep, setTermsStep] = useState(0);
  const termsGroups = useMemo(() => groupTerms(data?.item_questions), [data?.item_questions]);
  const missingQuestionTabs = new Set([
    ...(data?.unanswered_questions || []).filter(step => step !== 'items'),
    ...termsGroups.flatMap((group, index) => group.some(needsTermAnswer) ? [`items:${index}`] : []),
  ]);
  const currentTermsStep = Math.min(termsStep, Math.max(0, termsGroups.length - 1));
  const currentTerms = termsGroups[currentTermsStep] || [];
  const visibleTermsIds = new Set(currentTerms.map(question => question.id));
  const termsBody = useRef<HTMLDivElement>(null);
  function changeTermsStep(step: number) {
    setTermsStep(step);
    setTermsValidationAttempt(0);
    setTermsError('');
    termsBody.current?.scrollTo({ top: 0 });
  }
  function nextTermsStep() {
    if (currentTerms.some(q => failedAnswers.current.has(q.id) || !q.saved || q.saved.pending ||
      (q.answers.find(a => a.id === q.saved?.answer_id)?.acknowledge && !q.saved.acknowledged))) {
      setTermsError(''); setTermsValidationAttempt(value => value + 1); return;
    }
    if (currentTermsStep < termsGroups.length - 1) changeTermsStep(currentTermsStep + 1);
    else setShowQuestions(false);
  }
  const answerQueue = useRef<Promise<void>>(Promise.resolve());
  const answerPending = useRef(0);
  const answerRevision = useRef(0);
  const failedAnswers = useRef(new Set<string>());
  const [answersSaving, setAnswersSaving] = useState(false);
  const [answerSaveStarted, setAnswerSaveStarted] = useState(false);
  useEffect(() => {
    if (!answersSaving) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [answersSaving]);
  const [showInventoryList, setShowInventoryList] = useState(false);
  // The list window loads the list when the page opens and stays loaded while hidden; the item list row shows the
  // totals it shows. When another page changes the list, the open window loads it again in place; a hidden one is
  // replaced, which loads it again.
  const [inventoryVersion, setInventoryVersion] = useState(0);
  const [inventoryReload, setInventoryReload] = useState(0);
  // None until the list window has loaded the list: the row stays hidden until then.
  const [inventorySummary, setInventorySummary] = useState<InventoryTotals | null>(null);
  const [packingSelection, setPackingSelection] = useState<Record<string, string>>({});
  const [packingStep, setPackingStep] = useState<'stops' | 'elevator' | 'access' | 'stairs' | 'storage' | 'bulky' | 'package' | 'items'>('bulky');
  const [packingSection,setPackingSection]=useState<'service'|'boxes'|'protection'>('service');
  const [packageSelection, setPackageSelection] = useState<PackingSelection>({ mode: 'none', unpacking: false, item_ids: [] });
  const [calculatingPrice, setCalculatingPrice] = useState(false);
  const [calculationError, setCalculationError] = useState('');
  // Why the calculator gave no price (HTTP 422): the list and answers are saved. The rep sees it, the customer a notice.
  const [priceError, setPriceError] = useState('');
  const isPriceFailure = (error: unknown) => (error as {status?: number}).status === 422;
  const priceProblem = data?.pricing_error || priceError;
  const [stopsIncomplete,setStopsIncomplete]=useState<Record<string,boolean>>({});
  const [stopsMissing,setStopsMissing]=useState(false);
  const [elevatorAnswers, setElevatorAnswers] = useState<Record<string, boolean | 'unknown' | null>>({});
  const [elevatorMissing, setElevatorMissing] = useState(false);
  const [carryAnswers, setCarryAnswers] = useState<Record<string, number | 'unknown' | null>>({});
  const [carryMissing, setCarryMissing] = useState(false);
  const [stairsAnswers, setStairsAnswers] = useState<Record<string, number | 'unknown' | null>>({});
  const [stairsMissing, setStairsMissing] = useState(false);
  const [storageDate, setStorageDate] = useState('');
  const [storageMissing, setStorageMissing] = useState(false);
  const [shuttleAnswer, setShuttleAnswer] = useState<boolean | 'unknown' | null>(null);
  const [shuttleMissing, setShuttleMissing] = useState(false);
  useEffect(() => {
    setShuttleAnswer(data?.shuttle?.unknown ? 'unknown' : data?.shuttle?.answer ?? null);
    setShuttleMissing(false);
  }, [data?.shuttle?.revision]);
  const [packingError, setPackingError] = useState('');
  const money = (amount: number) => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount);
  async function selectReport(id: string) {
    setCalculatingPrice(true);
    try {
      await call(`/reports/${encodeURIComponent(id)}/select`, {});
      setFiles(current => current.filter(file => file.status !== 'Uploaded'));
    } finally {
      try { await refreshDetails(); }
      finally { setCalculatingPrice(false); }
    }
  }
  async function removeReportFile(id: string) {
    setBusy(true);
    try {
      await call(`/files/${encodeURIComponent(id)}`, undefined, 'DELETE');
      // Only the gallery changes; nothing reloads until the next report.
      setData(previous => previous ? {...previous, editable_files: (previous.editable_files || previous.files).filter(file => file.id !== id)} : previous);
      setReportState('idle');
    } finally { setBusy(false); }
  }
  type PricingChange = { kind: 'additional_protection' | 'material' | 'inventory_boxes' | 'extra_stops' | 'elevator' | 'long_carry' | 'stairs' | 'storage' | 'mode' | 'unpacking' | 'box' | 'bulky' | 'shuttle'; material_item?:import('./CustomerPackingOptions').AdditionalMaterialItem|null; box_quantities?:Record<string,number>; stop_change?:import('./CustomerExtraStopsQuestion').ExtraStopChange; stops?: string[]; has_stops?: boolean; revision?: string; location?: 'pickup' | 'delivery'; flights?: number; carry_feet?: number; access_unknown?: boolean; carry_unknown?: boolean; carry_acknowledged?: boolean; elevator?: boolean; materials?: boolean; available_date?: string; item_id?: string; mode?: 'full' | 'partial' | 'none'; enabled?: boolean; service?: 'packing' | 'crating' | null };
  const failedPricing = useRef(new Map<string, PricingChange>());
  function savePricingChange(change: PricingChange) {
    if (readOnly) return;
    const id = `pricing:${change.kind}:${change.location || change.item_id || ''}:${change.stop_change?.previous || change.stop_change?.address || ''}`;
    answerPending.current += 1;
    answerRevision.current += 1;
    setAnswersSaving(true);
    setAnswerSaveStarted(true);
    const task = answerQueue.current.then(async () => {
      try {
        let payload: PricingChange & {route_origin?:string} = change;
        if(change.kind === 'extra_stops' && change.stop_change?.address) {
          const origin=(change.location==='pickup'?data?.pickup:data?.delivery)||'';
          const address=change.stop_change.address;
          const saved=data?.extra_stops?.locations.find(group=>group.location===change.location)?.stops.find(stop=>stop.address===address);
          payload={...change,route_origin:origin,stop_change:{...change.stop_change,meters:saved?.meters??await browserDrivingMeters(data?.google_maps_browser_key||'',origin,address)}};
        }
        applyPricingDelta(await call('/packing?compact=true', { change: payload }));
        // Box counts are saved on the inventory rows: the list window loads the list again, and the row's totals with it.
        if (['inventory_boxes', 'mode'].includes(change.kind)) setInventoryVersion(version => version + 1);
        failedPricing.current.delete(id);
        failedAnswers.current.delete(id);
        setPackingError(failedPricing.current.size ? 'Some choices could not be saved. Please retry.' : '');
      } catch (error) {
        failedPricing.current.set(id, change);
        failedAnswers.current.add(id);
        setPackingError((error as Error).message);
      } finally {
        answerPending.current -= 1;
        if (!answerPending.current) setAnswersSaving(false);
      }
    });
    answerQueue.current = task.catch(() => {});
  }
  // A saved answer returns only what it changed: its part of the price data, the price lines and total,
  // and its unanswered questions. Merge those in; nothing reloads.
  function applyPricingDelta(result: PricingDelta) {
    setData(previous => {
      if (!previous) return previous;
      const kept = (previous.unanswered_questions || []).filter(id => !result.unanswered_scope.some(prefix => id.startsWith(prefix)));
      return {...previous, ...result.options,
        unanswered_questions: [...new Set([...kept, ...result.unanswered])],
        ...(result.item_questions && answerPending.current <= 1 ? {item_questions: result.item_questions} : {}),
        ...(result.cuft != null && previous.spark ? {spark: {...previous.spark, cuft: result.cuft}} : {}),
        estimate: previous.estimate && result.charges ? {...previous.estimate, price: result.price ?? previous.estimate.price, charges: result.charges} : previous.estimate,
        ...(result.fee_tabs ? {fee_tabs: {...previous.fee_tabs, ...result.fee_tabs}} : {}),
        ...(result.tab_discounts ? {tab_discounts: result.tab_discounts} : {}),
        ...(previous.signature_status === 'signed' ? {signature_changed: true} : {})};
    });
  }
  // The pickup window's end, from the delivery step: saved like the pickup date beside it.
  async function saveStoragePickupEnd(date: string) {
    if (readOnly) return;
    answerPending.current += 1;
    answerRevision.current += 1;
    setAnswersSaving(true);
    const task = answerQueue.current.then(async () => {
      const result = await call('/details', { pickup_window_end: date });
      setData(previous => ({...(previous || emptyDetails()), ...result}));
    });
    answerQueue.current = task.catch(() => {});
    try { await task; }
    finally {
      answerPending.current -= 1;
      if (!answerPending.current) setAnswersSaving(false);
    }
  }
  async function saveStoragePickup(date: string) {
    if (readOnly) return;
    answerPending.current += 1;
    answerRevision.current += 1;
    setAnswersSaving(true);
    const task = answerQueue.current.then(async () => {
      const result = await call('/details', { move_date: date });
      // The reply is the move and its pricing; the rest of the page is unchanged.
      setData(previous => ({...(previous || emptyDetails()), ...result}));
      setStorageDate(previous => previous && previous < date ? '' : previous);
      setStorageMissing(false);
    });
    answerQueue.current = task.catch(() => {});
    try { await task; }
    finally {
      answerPending.current -= 1;
      if (!answerPending.current) setAnswersSaving(false);
    }
  }
  const distanceRepairs = useRef(new Set<string>());
  const stopDistanceState = JSON.stringify([session, data?.pickup, data?.delivery, data?.extra_stops]);
  useEffect(() => {
    if (!session || !data) return;
    for (const group of data.extra_stops?.locations || []) {
      const routeKey = JSON.stringify([session, group.location, group.origin, group.stops.map(stop => stop.address)]);
      if (!group.stops.some(stop => stop.miles == null)) {
        distanceRepairs.current.delete(routeKey);
        continue;
      }
      if (distanceRepairs.current.has(routeKey)) continue;
      distanceRepairs.current.add(routeKey);
      for(const stop of group.stops.filter(stop=>stop.miles==null))savePricingChange({kind:'extra_stops',location:group.location,has_stops:true,stop_change:{previous:stop.address,address:stop.address}});
    }
  }, [stopDistanceState]);
  function changePackage(next: PackingSelection) {
    const previous = packageSelection;
    setPackageSelection(next);
    if (next.mode !== previous.mode) {
      if (next.mode === 'full') { setPackingSection('service'); termsBody.current?.scrollTo({top:0}); }
      savePricingChange({ kind: 'mode', mode: next.mode });
    }
    else if (next.has_additional_protection !== previous.has_additional_protection) savePricingChange({kind:'additional_protection',enabled:next.has_additional_protection === true});
    else if (next.unpacking !== previous.unpacking) savePricingChange({ kind: 'unpacking', enabled: next.unpacking });
    else if(JSON.stringify(next.box_quantities||{})!==JSON.stringify(previous.box_quantities||{})) {
      const changed=Object.fromEntries([...new Set([...Object.keys(next.box_quantities||{}),...Object.keys(previous.box_quantities||{})])]
        .filter(id=>(next.box_quantities?.[id]||0)!==(previous.box_quantities?.[id]||0)).map(id=>[id,next.box_quantities?.[id]||0]));
      for(const [item_id,quantity] of Object.entries(changed))savePricingChange({kind:'inventory_boxes',item_id,box_quantities:{[item_id]:quantity}});
    }
    else if(JSON.stringify(next.additional_items||{})!==JSON.stringify(previous.additional_items||{})) {
      const id=[...new Set([...Object.keys(next.additional_items||{}),...Object.keys(previous.additional_items||{})])].find(id=>JSON.stringify(next.additional_items?.[id])!==JSON.stringify(previous.additional_items?.[id]));
      if(id)savePricingChange({kind:'material',item_id:id,material_item:next.additional_items?.[id]||null});
    }
    else {
      const nextMaterials = next.material_item_ids ?? next.item_ids;
      const previousMaterials = previous.material_item_ids ?? previous.item_ids;
      const id = [...new Set([...next.item_ids, ...previous.item_ids, ...nextMaterials, ...previousMaterials])].find(id => next.item_ids.includes(id) !== previous.item_ids.includes(id) || nextMaterials.includes(id) !== previousMaterials.includes(id));
      if (id) savePricingChange({ kind: 'box', item_id: id, enabled: next.item_ids.includes(id), materials: nextMaterials.includes(id) });
    }
  }
  // The saved packing choice, as loaded or returned by a save. Taken as the page's choice unless a save is still on its
  // way: then the page's choice is newer (the inventory window or the questions just changed it), and the save brings
  // the saved one back when it is done.
  const savedPackingSelection = data?.packing_package?.selection;
  function takeSavedPackageSelection(saved = savedPackingSelection) {
    if (answerPending.current) return;
    setPackageSelection(saved || { mode: 'none', unpacking: false, item_ids: [] });
  }
  // What the inventory window shows before the questions are ever opened; while they are open they keep their copy.
  useEffect(() => {
    if (savedPackingSelection && !showQuestions) takeSavedPackageSelection();
  }, [savedPackingSelection, showQuestions]); // eslint-disable-line react-hooks/exhaustive-deps
  // The inventory window's item packing: the very options the packing questions show (their data, as loaded): the
  // required ones, and the optional ones once the customer said they have more items, as the questions show them; only
  // while items are packed one by one. Saved as the questions save them.
  const packingItems = data?.packing_package?.items;
  const itemPacking = useMemo(() => {
    if (!packingItems || packageSelection.mode !== 'none') return undefined;
    const options = packingItems.filter(item => item.available !== false
      && ((item.requirement || 'required') === 'required' || packageSelection.has_additional_protection === true));
    const materials = packageSelection.material_item_ids ?? packageSelection.item_ids;
    return {
      options,
      // CP: movers pack with materials, as the questions' CP choice saves it.
      picked: packageSelection.item_ids.filter(id => materials.includes(id)),
      onChange: (changes: {id: string; cp: boolean}[]) => {
        setPackageSelection(previous => {
          const ids = new Set(previous.item_ids);
          const withMaterials = new Set(previous.material_item_ids ?? previous.item_ids);
          for (const {id, cp} of changes) {
            if (cp) { ids.add(id); withMaterials.add(id); } else { ids.delete(id); withMaterials.delete(id); }
          }
          return {...previous, item_ids: [...ids], material_item_ids: [...withMaterials]};
        });
        for (const {id, cp} of changes) savePricingChange({kind: 'box', item_id: id, enabled: cp, materials: cp});
      },
    };
  }, [packingItems, packageSelection]); // eslint-disable-line react-hooks/exhaustive-deps
  type PricingStep = typeof packingStep;
  const pricingSteps: PricingStep[] = [
    ...(data?.extra_stops ? ['stops'] as PricingStep[] : []),
    ...(data?.elevator ? ['elevator'] as PricingStep[] : []),
    ...(data?.long_carry || data?.shuttle ? ['access'] as PricingStep[] : []),
    ...(data?.stairs ? ['stairs'] as PricingStep[] : []),
    ...(data?.storage ? ['storage'] as PricingStep[] : []),
    ...(data?.packing_items?.length ? ['bulky'] as PricingStep[] : []),
    ...(data?.packing_package ? ['package'] as PricingStep[] : []),
    ...(data?.item_questions?.length ? ['items'] as PricingStep[] : []),
  ];
  const nextPricing = pricingSteps[pricingSteps.indexOf(packingStep)+1];
  const nextPricingLabels: Record<PricingStep,string> = { stops:'additional stops', elevator:'elevator', access:'truck access', stairs:'stairs', storage:'delivery date', bulky:'bulky items', package:'packing services', items:'moving terms' };
  const packingSections:('service'|'boxes'|'protection')[]=['service',...(packageSelection.mode==='none'?['protection'] as const:[]),...(packageSelection.mode !== 'full' && data?.packing_package?.box_items?.length?['boxes'] as const:[])];
  const nextPackingSection=packingSections[packingSections.indexOf(packingSection)+1];
  useEffect(() => { setElevatorAnswers(Object.fromEntries((data?.elevator?.locations || []).map(row => [row.location,row.unknown ? 'unknown' : row.uses_elevator]))); setElevatorMissing(false); }, [data?.elevator?.locations.map(row => row.revision).join(':')]);
  const pickupCarry = data?.long_carry?.locations.find(row => row.location === 'pickup');
  const deliveryCarry = data?.long_carry?.locations.find(row => row.location === 'delivery');
  const showDeliveryCarry = !!deliveryCarry && (!data?.shuttle || data.shuttle.automatic || shuttleAnswer === false);
  useEffect(() => { setCarryAnswers(Object.fromEntries((data?.long_carry?.locations || []).map(row => [row.location,row.unknown && row.acknowledged ? 'unknown' : row.distance_feet]))); setCarryMissing(false); }, [data?.long_carry?.locations.map(row => row.revision).join(':')]);
  useEffect(() => { setStairsAnswers(Object.fromEntries((data?.stairs?.locations || []).map(row => [row.location,row.unknown ? 'unknown' : row.flights]))); setStairsMissing(false); }, [data?.stairs?.locations.map(row => row.revision).join(':')]);
  function combinedPricingStep(step: string): PricingStep {
    if (step.startsWith('stops_')) return 'stops';
    if (step.startsWith('elevator_')) return 'elevator';
    if (step.startsWith('carry_') || step === 'shuttle') return 'access';
    if (step.startsWith('stairs_')) return 'stairs';
    if (step === 'protection') return 'package';
    return step as PricingStep;
  }
  function stepNeedsAnswer(step: PricingStep) {
    if (step === 'stops') return missingQuestionTabs.has(step) || [...missingQuestionTabs].some(id => id.startsWith('stops_'));
    if (step === 'elevator') return missingQuestionTabs.has(step) || [...missingQuestionTabs].some(id => id.startsWith('elevator_'));
    if (step === 'access') return missingQuestionTabs.has(step) || [...missingQuestionTabs].some(id => id.startsWith('carry_') || id === 'shuttle');
    if (step === 'stairs') return missingQuestionTabs.has(step) || [...missingQuestionTabs].some(id => id.startsWith('stairs_'));
    if (step === 'package') return missingQuestionTabs.has('package') || missingQuestionTabs.has('protection');
    return missingQuestionTabs.has(step);
  }
  function previousPricingStep() {
    if (packingStep === 'items' && currentTermsStep > 0) { changeTermsStep(currentTermsStep - 1); return; }
    if(packingStep==='package'&&packingSections.indexOf(packingSection)>0){setPackingSection(packingSections[packingSections.indexOf(packingSection)-1]);termsBody.current?.scrollTo({top:0});return;}
    const previous = pricingSteps[pricingSteps.indexOf(packingStep)-1];
    if (previous) setPackingStep(previous); else setShowQuestions(false);
  }
  async function nextPricingStep(currentActionSaved = false) {
    if (packingStep === 'package' && packingSection === 'protection') {
      if (packageSelection.has_additional_protection == null) {
        setPackingError('Confirm whether you have fragile or fabric items.');
        return;
      }
    }
    if(!currentActionSaved && packingStep === 'package' && packingSection === 'service' && data?.unanswered_questions?.includes('package')) {
      savePricingChange({kind:'mode',mode:packageSelection.mode});
    }
    if (packingStep === 'stops' && data?.extra_stops?.locations.some(group => stopsIncomplete[group.location] || group.answer == null || (group.answer && !group.stops.length))) { setStopsMissing(true); return; }
    if (packingStep === 'elevator' && data?.elevator?.locations.some(location => elevatorAnswers[location.location] == null)) { setElevatorMissing(true); return; }
    if (packingStep === 'access' && pickupCarry && carryAnswers.pickup == null) { setCarryMissing(true); return; }
    if (packingStep === 'access' && showDeliveryCarry && carryAnswers.delivery == null) { setCarryMissing(true); return; }
    if (packingStep === 'stairs' && data?.stairs?.locations.some(location => stairsAnswers[location.location] == null)) { setStairsMissing(true); return; }
    if (packingStep === 'storage' && (!storageDate || !data?.storage?.pickup_date || storageDate < data.storage.pickup_date)) { setStorageMissing(true); return; }
    if (packingStep === 'access' && data?.shuttle && !data.shuttle.automatic && shuttleAnswer === null) { setShuttleMissing(true); return; }
    if (packingStep === 'bulky' && Object.values(packingSelection).some(value => !value)) { setPackingError('Choose packing or crating for each checked item.'); return; }
    if (failedPricing.current.size) { setPackingError('Please retry the choices that could not be saved.'); return; }
    setPackingError(''); setStairsMissing(false);
    if(packingStep==='package'&&nextPackingSection){setPackingSection(nextPackingSection);termsBody.current?.scrollTo({top:0});return;}
    if (nextPricing) setPackingStep(nextPricing); else setShowQuestions(false);
  }
  const [themeColor, setThemeColor] = useState<string>(() => bootstrap?.move?.company_details?.color || '#214c3e');
  // The company's header on the verification screen, before the move itself is loaded.
  const [verifyCompany, setVerifyCompany] = useState<CompanyHeaderDetails | undefined>(undefined);
  const previews=useRef<string[]>([]);
  const base=`${API_BASE}/api/public-moves/${accessId}`;
  // This open page's id: its saves are announced to the move's other open pages, not back to it.
  const [pageId] = useState(() => typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);
  const headers={'x-public-link':key,'x-public-session':session,'x-page-id':pageId};

  const [pdfBusy, setPdfBusy] = useState(false);
  const [pdfError, setPdfError] = useState('');
  function openRequiredQuestions(missing: string[], source = data) {
    if (pricingLoading || pricingLoadError) return;
    const data = source;
    if(!data)return;
    setPackingSelection(Object.fromEntries(data.packing_items.filter(item=>item.selected).map(item=>[item.id,item.selected_service || ''])));
    takeSavedPackageSelection(data.packing_package?.selection);
    setStorageDate(data.storage?.available_date || '');
    setShuttleAnswer(data.shuttle?.unknown ? 'unknown' : data.shuttle?.answer ?? null);
    const target = requiredQuestionTarget(missing, groupTerms(data.item_questions));
    setPackingError('');setTermsError('');setTermsStep(target.termsIndex);setTermsValidationAttempt(1);
    setPackingStep(combinedPricingStep(target.step));
    setPackingSection(target.step === 'protection' ? 'protection' : 'service');
    setStopsMissing(missing.some(step => step.startsWith('stops_')));
    setElevatorMissing(missing.some(step => step.startsWith('elevator_')));
    setCarryMissing(missing.some(step => step.startsWith('carry_')) || missing.includes('shuttle'));
    setStairsMissing(missing.some(step => step.startsWith('stairs_')));
    setStorageMissing(missing.includes('storage'));
    setShuttleMissing(missing.includes('shuttle'));
    setShowQuestions(true);
    termsBody.current?.scrollTo({top:0});
  }
  function groupedCharges() {
    type Charge = NonNullable<NonNullable<Details['estimate']>['charges']>[number];
    type Group = Charge & {children?: (Charge & {heading?: string; displayName?: string})[]; target?: NonNullable<ReturnType<typeof chargeQuestion>>; tab?: string};
    const result: Group[] = [];
    const groups = new Map<string, Group>();
    const titles: Record<PricingStep, string> = {stops: 'Additional stops', elevator: 'Elevator', access: 'Truck access', stairs: 'Stairs', storage: 'Storage', bulky: 'Packing & crating', package: 'Packing services', items: 'Moving terms'};
    for (const charge of data?.estimate?.charges || []) {
      const target = chargeQuestion(charge);
      if (!target) { result.push(charge); continue; }
      const key = `${target.step}:${target.section || ''}`;
      let group = groups.get(key);
      if (!group) {
        const section = target.section === 'boxes' ? 'Boxes' : target.section === 'protection' ? 'Item protection' : target.section === 'service' ? 'Service' : '';
        group = {name: titles[target.step] + (section ? ` - ${section}` : ''), description: '', total: 0, children: [], target, tab: key};
        groups.set(key, group);
        result.push(group);
      }
      group.children!.push(charge);
      group.total += charge.pending ? 0 : charge.total;
      group.pending ||= charge.pending;
    }
    for (const group of groups.values()) {
      const target = group.target!;
      const location = (name: string) => /pickup/i.test(name) ? 0 : /delivery/i.test(name) ? 1 : 2;
      if (['stops', 'elevator', 'access', 'stairs'].includes(target.step)) {
        group.children!.sort((a, b) => location(a.name) - location(b.name) ||
          (target.step === 'access' ? Number(!/shuttle/i.test(a.name)) - Number(!/shuttle/i.test(b.name)) : 0) ||
          a.name.localeCompare(b.name, undefined, {numeric: true}));
        let previous = '';
        group.children = group.children!.map(child => {
          const heading = location(child.name) === 0 ? 'Pickup' : location(child.name) === 1 ? 'Delivery' : '';
          const displayName = target.step === 'stops' ? child.name.replace(/^(extra|additional) (pickup|delivery) /i, '') : child.name.replace(/^(pickup|delivery) /i, '');
          const row = {...child, heading: heading !== previous ? heading : undefined, displayName: displayName.charAt(0).toUpperCase() + displayName.slice(1)};
          previous = heading;
          return row;
        });
      }
      if (target.step === 'package') {
        const names = target.section === 'boxes' ? (data?.packing_package?.box_items || []).map(item => `${item.label} Packing`) : target.section === 'protection' ? (data?.packing_package?.items || []).map(item => `${item.label} Packing`) : ['Full packing', 'Partial packing', 'Unpacking'];
        const rank = (name: string) => { const index = names.indexOf(name); return index < 0 ? names.length : index; };
        group.children!.sort((a, b) => rank(a.name) - rank(b.name));
      }
    }
    const rank = (group: Group) => group.target ? pricingSteps.indexOf(group.target.step) * 3 + (['service', 'protection', 'boxes'].indexOf(group.target.section || 'service')) : -1;
    return result.sort((a, b) => rank(a) - rank(b));
  }
  // A price line's tab comes from the server (fee_tabs), the same grouping the PDFs use for their fee rows.
  function chargeQuestion(charge: {id?: string}): {step: PricingStep; section?: 'service' | 'boxes' | 'protection'} | null {
    const tab = charge.id ? data?.fee_tabs?.[charge.id] : undefined;
    if (!tab) return null;
    const [step, section] = tab.split(':') as [PricingStep, '' | 'service' | 'boxes' | 'protection'];
    return section ? {step, section} : {step};
  }
  function openChargeQuestion(target: {step: PricingStep; section?: 'service' | 'boxes' | 'protection'}) {
    openRequiredQuestions([]);
    setElevatorAnswers(Object.fromEntries((data?.elevator?.locations || []).map(row => [row.location, row.unknown ? 'unknown' : row.uses_elevator])));
    setCarryAnswers(Object.fromEntries((data?.long_carry?.locations || []).map(row => [row.location, row.unknown && row.acknowledged ? 'unknown' : row.distance_feet])));
    setStairsAnswers(Object.fromEntries((data?.stairs?.locations || []).map(row => [row.location, row.unknown ? 'unknown' : row.flights])));
    setStopsIncomplete({});
    setTermsValidationAttempt(0);
    setPackingStep(target.step);
    setPackingSection(target.section || 'service');
  }
  function openExtraStops() {
    openRequiredQuestions([]);
    setPackingStep('stops');
    setStopsIncomplete({});
    setStopsMissing(false);
    setTermsValidationAttempt(0);
  }
  const priceCalculationRunning = useRef(false);
  type FeeRoute = {kind: 'origin' | 'delivery' | 'area'; origin: string; destination: string; revision: string; meters: number | null};
  const mileageAttempts = useRef(new Set<string>());
  const mileageRequests = useRef(new Map<string, Promise<number>>());
  async function saveBrowserMileage(routes: FeeRoute[], apiKey: string, retry = false) {
    const missing = routes.filter(row => row.meters == null && (retry || !mileageAttempts.current.has(row.revision)));
    if (!missing.length) return false;
    missing.forEach(row => mileageAttempts.current.add(row.revision));
    const distances = await Promise.all(missing.map(async row => {
      let request = mileageRequests.current.get(row.revision);
      if (!request) {
        request = browserDrivingMeters(apiKey, row.origin, row.destination);
        mileageRequests.current.set(row.revision, request);
      }
      try { return {kind: row.kind, revision: row.revision, meters: await request}; }
      finally { mileageRequests.current.delete(row.revision); }
    }));
    await call('/mileage', {routes: distances});
    return true;
  }
  // What the inventory's Done does: once the service answers are saved, price the list (or start its report), then
  // reload the list, volume and price.
  async function finishInventory() {
    await answerQueue.current;
    if (failedAnswers.current.size || failedPricing.current.size) {
      throw new Error('Your list is saved. Please retry saving your service answers before calculating the price.');
    }
    // An emptied list has nothing to price: the page shows the move as it is now.
    if (!inventorySummary?.items) { await Promise.allSettled([loadSection('inventory', true), loadSection('volume', true), loadSection('pricing', true)]); return; }
    let failure = '';
    try {
      await call(data?.spark?.status === 'completed' ? '/recalculate-price' : '/generate-inventory-report', {});
    } catch (error) {
      if (!isPriceFailure(error)) throw error;
      // The list is saved and only the price failed: the window closes, and the pricing area says why.
      failure = (error as Error).message;
    }
    // Done changes the list, volume and price; the rest of the page is unchanged.
    await Promise.allSettled([loadSection('inventory', true), loadSection('volume', true), loadSection('pricing', true)]);
    setPriceError(failure);
    setCalculationError('');
  }
  // A list without a price (Done never finished, or pricing failed): on opening, Done runs once for the customer.
  const autoFinished = useRef(false);
  useEffect(() => {
    if (autoFinished.current || !data || !sections.inventory.ready || !sections.pricing.ready) return;
    if (!inventorySummary?.items || data.estimate || data.spark?.status === 'queued' || data.spark?.status === 'running') return;
    autoFinished.current = true;
    setCalculatingPrice(true);
    finishInventory().catch(error => setCalculationError((error as Error).message)).finally(() => setCalculatingPrice(false));
  });
  async function recalculatePrice() {
    if (priceCalculationRunning.current) return;
    priceCalculationRunning.current = true;
    setCalculatingPrice(true);
    setCalculationError('');
    try {
      await answerQueue.current;
      if (failedAnswers.current.size || failedPricing.current.size) {
        throw new Error('Please retry saving your answers before calculating the price.');
      }
      const mileage = await call('/mileage');
      await saveBrowserMileage(mileage.routes, data?.google_maps_browser_key || '', true);
      await call('/recalculate-price', {});
      await refreshDetails();
    } catch (error) {
      if (isPriceFailure(error)) setPriceError((error as Error).message);
      else setCalculationError((error as Error).message);
    } finally {
      priceCalculationRunning.current = false;
      setCalculatingPrice(false);
    }
  }
  // Rep only: price the job on the current sheet that fits it instead of the one it keeps.
  const [usingCurrentSheet, setUsingCurrentSheet] = useState(false);
  async function switchToCurrentPriceSheet() {
    setUsingCurrentSheet(true);
    setCalculationError('');
    try {
      const result = await call('/use-current-price-sheet', {});
      setData(previous => previous ? {...previous, price_sheet: result.price_sheet} : previous);
      await refreshDetails();
    } catch (error) {
      if (isPriceFailure(error)) setPriceError((error as Error).message);
      else setCalculationError((error as Error).message);
    } finally {
      setUsingCurrentSheet(false);
    }
  }
  const [preparedEstimate, setPreparedEstimate] = useState('');
  const [preparedSigned, setPreparedSigned] = useState(false);
  const [preparedApproved, setPreparedApproved] = useState(false);
  // On the rep page, the move day when it is marked Full on the dispatch calendar: the estimate alerts it.
  const [estimateFullDay, setEstimateFullDay] = useState<{ day: string; company: string } | null>(null);
  const shownEstimate = useRef('');
  shownEstimate.current = preparedEstimate;
  // Whether the open estimate shows a signature (signed here, elsewhere, or opened signed).
  const viewerSigned = useRef(false);
  const [estimateViewerOpen, setEstimateViewerOpen] = useState(false);
  // Each opening of the estimate is a new viewer; the approved copy arriving while it is open keeps the same one.
  const [estimateOpening, setEstimateOpening] = useState(0);
  // Counts the estimate signed on another open page while the viewer is open: it then shows the signed copy.
  const [estimateSignedElsewhere, setEstimateSignedElsewhere] = useState(0);
  // Counts the signature removed on another open page while the viewer is open: it then shows the unsigned copy.
  const [estimateSignatureRemovedElsewhere, setEstimateSignatureRemovedElsewhere] = useState(0);
  const [inventoryPdf, setInventoryPdf] = useState<{ url: string; filename: string; title?: string; description?: string } | null>(null);
  const [workOrderBusy, setWorkOrderBusy] = useState(false);
  const [invoiceBusy, setInvoiceBusy] = useState(false);
  const [billOfLadingOpen, setBillOfLadingOpen] = useState(false);
  // Counts changes to the Bill of Lading on another open page while it is open: it then loads again in place.
  const [billOfLadingChanged, setBillOfLadingChanged] = useState(0);
  // Downloaded PDFs are named "<kind> - <customer> - <company>.pdf".
  function pdfName(kind: string) {
    const clean = (value: string) => value.replace(/[<>:"/\\|?*\u0000-\u001f\u007f]/g, '').trim().replace(/\.+$/, '');
    return [kind, clean(data?.name || ''), clean(data?.company_details?.name || data?.company || '')].filter(Boolean).join(' - ') + '.pdf';
  }
  // The signed estimate with the current notes and payments after the signature.
  async function openWorkOrder() {
    setPdfError('');
    setWorkOrderBusy(true);
    try {
      const response = await fetch(base + '/work-order.pdf', { headers, cache: 'no-store' });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw new Error(typeof result.detail === 'string' ? result.detail : `Could not open the work order (HTTP ${response.status}). Please try again.`);
      }
      setInventoryPdf({ url: URL.createObjectURL(await response.blob()), filename: pdfName('Work order'),
        title: 'Work order', description: 'The signed estimate with the team notes and payments.' });
    } catch (error) {
      setPdfError((error as Error).message);
    } finally {
      setWorkOrderBusy(false);
    }
  }
  // One invoice for the job: its prices, each payment with its confirmation number, and the balance due.
  async function openInvoice() {
    setPdfError('');
    setInvoiceBusy(true);
    try {
      const response = await fetch(base + '/invoice.pdf', { headers, cache: 'no-store' });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw new Error(typeof result.detail === 'string' ? result.detail : `Could not open the invoice (HTTP ${response.status}). Please try again.`);
      }
      setInventoryPdf({ url: URL.createObjectURL(await response.blob()), filename: pdfName('Invoice'),
        title: 'Invoice', description: 'Your charges, your payments and the balance due.' });
    } catch (error) {
      setPdfError((error as Error).message);
    } finally {
      setInvoiceBusy(false);
    }
  }
  const [estimatePdfUrl, setEstimatePdfUrl] = useState('');
  // After Re-sign clears the signature: the status it answered with, the signature off its report, then the current
  // estimate (a new copy if anything changed).
  function openCurrentEstimate(result: SignatureRemoved) {
    // The removed signature's note goes with it; the next load says whether a signature left on the job has changes since.
    setData(previous => previous ? {...previous, signature_status: result.signature_status, signature_changed: false,
      signature_requires_resign: result.signature_status === 'changed', work_order_available: result.work_order_available,
      bill_of_lading: result.bill_of_lading, price_sheet: result.price_sheet ?? previous.price_sheet,
      report_history: previous.report_history?.map(report => ({...report, signatures: (report.signatures || []).filter(item => item.id !== result.removed_id)}))} : previous);
    void openEstimate(true);
  }
  // The open estimate follows changes made on the move's other pages: approved, signature removed, or anything that
  // changes the estimate. It asks for the estimate to sign now, keeping the copy on screen when it says the same, and
  // otherwise shows the new one in its place without closing. One check runs at a time; changes meanwhile run one more.
  const estimateSync = useRef<{ running: boolean; again: boolean; removed: boolean }>({ running: false, again: false, removed: false });
  async function syncOpenEstimate(signatureRemoved = false) {
    const sync = estimateSync.current;
    sync.removed ||= signatureRemoved;
    if (sync.running) { sync.again = true; return; }
    sync.running = true;
    try {
      do {
        sync.again = false;
        const viewing = shownEstimate.current;
        const removed = sync.removed;
        sync.removed = false;
        if (!viewing || (viewerSigned.current && !removed)) continue;
        try {
          const prepared = await call('/estimate-signatures', {viewing});
          if (!prepared.id) continue;
          let url = '';
          if (!prepared.same) {
            const response = await fetch(base + '/estimate-signatures/' + encodeURIComponent(prepared.id) + '/pdf', { headers, cache: 'no-store' });
            if (!response.ok) continue;
            url = URL.createObjectURL(new Blob([await response.blob()], {type:'application/pdf'}));
            previews.current.push(url);
          }
          // The viewer was closed or shows another copy by now.
          if (shownEstimate.current !== viewing) continue;
          if (url) setEstimatePdfUrl(url);
          setPreparedEstimate(prepared.id);
          setPreparedSigned(false);
          setPreparedApproved(prepared.approved === true);
          if (removed) { viewerSigned.current = false; setEstimateSignatureRemovedElsewhere(count => count + 1); }
        } catch { /* The viewer keeps the copy it shows; reopening it shows the current estimate. */ }
      } while (sync.again);
    } finally { sync.running = false; }
  }
  // `signatureId`: the estimate the assistant prepared when the customer asked to sign in the chat. It sends one only
  // after the estimate is approved for signing; the server still checks that when the customer signs.
  async function openEstimate(current = false, signatureId = '') {
    setPdfError('');
    if(!signatureId && data?.unanswered_questions?.length) {
      openRequiredQuestions(data.unanswered_questions);
      return;
    }
    if(answerPending.current || failedAnswers.current.size || failedPricing.current.size) {
      openRequiredQuestions(pricingSteps);
      setPackingError('Please finish saving your answers before viewing the estimate.');
      return;
    }
    setEstimateViewerOpen(true);
    setEstimateOpening(count => count + 1);
    viewerSigned.current = false;
    setEstimatePdfUrl('');
    setPdfBusy(true);
    setPreparedEstimate('');
    setPreparedSigned(false);
    setPreparedApproved(false);
    setEstimateFullDay(null);
    try {
      // Signed: open the signed copy as saved. Otherwise a new estimate from what the page shows.
      const prepared = signatureId ? {id: signatureId, approved: true}
        : data?.signature_status === 'signed' && !current
        ? {id: (await call('/estimate-signatures')).items[0]?.id as string, signed: true}
        : await call('/estimate-signatures', {});
      if (!prepared.id) throw new Error('Could not find the signed estimate. Please try again.');
      const response = await fetch(base + '/estimate-signatures/' + encodeURIComponent(prepared.id) + '/pdf', { headers, cache: 'no-store' });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw Object.assign(new Error(typeof result.detail === 'string' ? result.detail : result.detail?.message || `Could not open the estimate (HTTP ${response.status}). Please try again.`), {detail: result.detail});
      }
      const url = URL.createObjectURL(new Blob([await response.blob()], {type:'application/pdf'}));
      previews.current.push(url);
      setEstimatePdfUrl(url);
      setPreparedEstimate(prepared.id);
      setPreparedSigned(prepared.signed === true);
      viewerSigned.current = prepared.signed === true;
      setPreparedApproved(prepared.signed === true || prepared.approved === true);
      setEstimateFullDay(prepared.full_day || null);
    } catch (error) {
      const failure = error as Error & {detail?: {unanswered_questions?: string[]}};
      const message = failure.message || 'Could not prepare the estimate. Please try again.';
      setPdfError(message);
      if (failure.detail?.unanswered_questions?.length) {
        setEstimateViewerOpen(false);
        openRequiredQuestions(failure.detail.unanswered_questions);
      }
    }
    finally { setPdfBusy(false); }
  }

  async function fetchSignedPdf(signatureId: string) {
    const response = await fetch(`${base}/estimate-signatures/${encodeURIComponent(signatureId)}/pdf`, { headers, cache: 'no-store' });
    if (!response.ok) throw new Error('Could not open the signed estimate. Please try again.');
    return response.blob();
  }
  async function fetchBillOfLadingPdf(signatureId: string) {
    const response = await fetch(`${base}/bill-of-lading-signatures/${encodeURIComponent(signatureId)}/pdf`, { headers, cache: 'no-store' });
    if (!response.ok) throw new Error('Could not open the signed Bill of Lading. Please try again.');
    return response.blob();
  }
  // A signed Bill of Lading spot joins its estimate in the history.
  function showBillOfLadingSignature(signature: SignedBillOfLading & { estimate_id: string }) {
    const row = { id: signature.id, name: signature.name, signed_at: signature.signed_at, spot: signature.spot };
    setData(previous => previous ? {...previous, report_history: previous.report_history?.map(report => ({...report,
      signatures: report.signatures?.map(item => item.id === signature.estimate_id ? {...item, bills_of_lading: [row, ...(item.bills_of_lading || [])]} : item)}))} : previous);
  }
  // Show a signature on its report row as soon as the estimate viewer closes.
  // A new signature: the estimate is signed, the signature joins its report in the history, and the work order may show.
  function showSignature(signature: SignResult) {
    const row = { id: signature.id, name: signature.name, signed_at: signature.signed_at };
    // Just signed: it matches what was signed, so no note that changes were made after signing.
    setData(previous => previous ? {...previous, signature_status: 'signed', signature_requires_resign: false, signature_changed: false,
      work_order_available: signature.work_order_available, bill_of_lading: signature.bill_of_lading,
      price_sheet: previous.price_sheet ? {...previous.price_sheet, signed: true, valid_until: null} : previous.price_sheet,
      report_history: previous.report_history?.map(report => report.id === signature.report_id
        ? {...report, signatures: [row, ...(report.signatures || []).filter(item => item.id !== signature.id)]} : report)} : previous);
  }
  async function call(path:string, body?:unknown, method?:string) {
    const httpMethod = method || (body===undefined ? 'GET' : 'POST');
    const controller = new AbortController();
    const timeout = (path === '/details' || path === '/summary' || path.startsWith('/sections/')) && httpMethod === 'GET'
      ? window.setTimeout(() => controller.abort(), 45000) : undefined;
    let response: Response;
    let result;
    try {
      response=await fetch(base+path,{method:httpMethod,headers:{...headers,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body),cache:'no-store',signal:controller.signal});
      result=await response.json().catch(()=>null);
      if (controller.signal.aborted) throw new Error('Request timed out');
    } catch (error) {
      if (controller.signal.aborted) throw new Error('Loading your move took too long. Please retry.');
      throw error;
    } finally {
      window.clearTimeout(timeout);
    }
    if (session && !customerSessionActive(session)) throw new Error('Please verify your phone or email to continue.');
    if(!response.ok){
      if(response.status===401){
        sessionStorage.removeItem(sessionKey);
        setSession('');
        setData(undefined);
        setSent(false);
      }
      throw Object.assign(new Error(typeof result?.detail==='string'?result.detail:result?.detail?.message || (response.status>=500 ? 'The server could not finish saving. Your entries are still here. Please try again.' : 'Please check your details and try again.')), {detail:result?.detail, status:response.status});
    }
    if(result===null) throw new Error('The server returned an incomplete response. Please try again.');
    return result;
  }
  useEffect(()=>{
    document.title='Your move';
    const referrer=document.createElement('meta');referrer.name='referrer';referrer.content='strict-origin';document.head.appendChild(referrer);
    const urls=previews.current;
    return ()=>{referrer.remove();urls.forEach(URL.revokeObjectURL);};
  },[]);
  // The session the page opened with (none when it opens on the verification screen): with it, a returning verified
  // customer counts as verified in the work queue, not as opening the page unverified.
  const [openingSession]=useState(session);
  useEffect(()=>{const abort=new AbortController();fetch(base+'/verify-options',{headers:{'x-public-link':key,...(openingSession&&customerSessionActive(openingSession)?{'x-public-session':openingSession}:{})},cache:'no-store',signal:abort.signal}).then(async r=>{const value=await r.json();if(!r.ok)throw new Error(value.detail||'This link is unavailable.');setRepPage(value.audience === 'rep');setCustomerCanEdit(value.customer_can_edit === true);setOptions(value.options);setLinkSms(value.link_sms || null);setLinkEmail(value.link_email || null);setChannel(value.options[0]?optionKey(value.options[0]):'');if(value.company?.color)setThemeColor(value.company.color);if(value.company?.name)setVerifyCompany(value.company);}).catch(e=>{if(!abort.signal.aborted)setError(e.message);});return ()=>abort.abort();},[base,key,verifyRound,openingSession]);
  useEffect(()=>{if(!sent)return;const t=setInterval(()=>setClock(Date.now()),1000);return ()=>clearInterval(t);},[sent]);
  async function send(){setBusy(true);setError('');try{const [picked,contactId]=channel.split(':');await call('/send-code',{channel:picked,...(contactId?{contact_id:contactId}:{})});setSent(true);setResendAt(Date.now()+60000);setClock(Date.now());}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function verify(){
    setBusy(true);setError('');
    try{
      const value=await call('/verify',{code});
      const expiresAt = value.expires_at ? Date.parse(value.expires_at) : Date.now() + Number(value.expires_in) * 1000;
      registerCustomerSession(value.session, expiresAt);
      sessionStorage.setItem(sessionKey + ':expiresAt', String(expiresAt));
      sessionStorage.setItem(sessionKey, value.session);
      if (value.move) {
        preloadedMove.current = true;
        setData(previous => ({...(previous || emptyDetails()), ...value.move}));
        setSections(previous => ({...previous, move: {ready:true, loading:false, error:''}}));
      }
      setSession(value.session);
      setCode('');
    }catch(e){
      setError((e as Error).message);
    }finally{
      setBusy(false);
    }
  }
  async function choose(list:FileList|null){
    if(!list?.length)return;
    try {
      // Snapshot the browser FileList before the input is reset or React runs the updater.
      const added:Pending[]=Array.from(list).map(file=>{
        const preview=file.type.startsWith('image/')?URL.createObjectURL(file):undefined;
        if(preview)previews.current.push(preview);
        return {id:crypto.randomUUID(),file,preview,progress:0,status:file.size===0?'Empty file':'Ready'};
      });
      await Promise.all(added.map(item => storePhoto(accessId || '', item.id, item.file)));
      setFiles(prev=>[...prev,...added]);setError('');
    } catch {setError('Could not save these files on this device. Check available storage and choose them again.');}
  }
  async function upload(){
    if (uploadLock.current) return;
    uploadLock.current = true;
    setBusy(true);setError('');
    let uploadedAny = false;
    try{for(const item of files.filter(f=>f.status==='Ready'||f.status==='Try again')){
      const update=(status:string,progress:number)=>setFiles(prev=>prev.map(f=>f.id===item.id?{...f,status,progress,error:undefined}:f));
      update('Uploading',0);
      try{
        const mime=item.file.type || 'application/octet-stream';
        const prepared=await call('/prepare-upload',{request_id:item.id,name:item.file.name,size:item.file.size,content_type:mime});
        let uploadedId:string=prepared.id;
        if(!prepared.completed){
          await new Promise<void>((resolve,reject)=>{const xhr=new XMLHttpRequest();xhr.open('POST',prepared.upload.url);xhr.timeout=0;xhr.upload.onprogress=e=>{if(e.lengthComputable)update('Uploading',Math.round(e.loaded/e.total*90));};xhr.onload=()=>xhr.status>=200&&xhr.status<300?resolve():reject(new Error('Upload interrupted. Please try again.'));xhr.onerror=xhr.ontimeout=()=>reject(new Error('Upload interrupted. Please try again.'));const form=new FormData();Object.entries(prepared.upload.fields as Record<string,string>).forEach(([k,v])=>form.append(k,v));form.append('file',item.file);xhr.send(form);});
          update('Finishing upload',95);uploadedId=(await call('/finish-upload',{request_id:item.id})).id;
        }
        await removePhoto(accessId || '', item.id);
        // Add the file to the gallery here; nothing reloads until the next report.
        const added={id:uploadedId,name:item.file.name,size:item.file.size,content_type:mime};
        setData(prev=>prev?{...prev,editable_files:[...(prev.editable_files||prev.files).filter(f=>f.id!==added.id),added]}:prev);
        update('Uploaded',100);
        uploadedAny = true;
      }catch(e){const message=(e as Error).message;setFiles(prev=>prev.map(f=>f.id===item.id?{...f,status:'Try again',progress:0,error:message}:f));}
    }
    if(uploadedAny) setReportState('idle');
    }finally{uploadLock.current = false;setBusy(false);}
  }
  async function walkthrough(){setBusy(true);setError('');try{const timezone=Intl.DateTimeFormat().resolvedOptions().timeZone;const result=await call(rescheduling?'/reschedule':'/walkthrough',{availability,timezone});setRequested(true);setRescheduling(false);meetingDialog.current?.close();setData(prev=>prev?{...prev,walkthrough:result,participant_url:''}:prev);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}

  function startEditMove(){
    if(!data)return;
    const baseline = {
      name:data.name||'',
      phone:data.phone||'',
      email:data.email||'',
      move_date:data.move_date?data.move_date.slice(0,10):'',
      pickup_window_end:data.pickup_window_end||'',
      pickup:data.pickup||'',
      delivery:data.delivery||'',
    };
    moveBaseline.current = baseline;
    setMoveDraft(baseline);
    const contacts=(data.contacts||[]).map(({kind,value})=>({kind,value}));
    contactsBaseline.current=JSON.stringify(contacts);
    setContactsDraft(contacts);
    addressDraft.current = { pickup: data.pickup || '', delivery: data.delivery || '', pickup_place: null, delivery_place: null };
    setMoveErrors({});
    setPicked([]);
    setEditingMove(true);
  }

  useEffect(() => { if (pickAddresses && !editingMove) startEditMove(); }, [pickAddresses, editingMove]); // eslint-disable-line react-hooks/exhaustive-deps

  // The customer's extra phones or emails in the edit form, each removable, and one more to add.
  function contactInputs(kind: 'phone' | 'email') {
    const label = kind === 'phone' ? 'Another phone number' : 'Another email address';
    return <>
      {contactsDraft.map((row, index) => row.kind !== kind ? null : (
        <div key={index} className="cm-extra-contact">
          <label>{label}<input type={kind === 'phone' ? 'tel' : 'email'} value={row.value}
            onChange={e => { const value = e.target.value; setContactsDraft(rows => rows.map((item, i) => i === index ? { ...item, value } : item)); }} /></label>
          <button type="button" className="cm-secondary-btn" onClick={() => setContactsDraft(rows => rows.filter((_, i) => i !== index))}>Remove</button>
        </div>
      ))}
      <button type="button" className="cm-secondary-btn cm-add-contact" onClick={() => setContactsDraft(rows => [...rows, { kind, value: '' }])}>
        {kind === 'phone' ? '+ Add another phone' : '+ Add another email'}
      </button>
    </>;
  }

  const [moveErrors,setMoveErrors] = useState<Record<string,string>>({});
  function clearMoveError(field: string) {
    if (moveErrors[field]) setMoveErrors(previous => { const next={...previous}; delete next[field]; return next; });
  }
  const latestMoveDraft = useRef(moveDraft);
  latestMoveDraft.current = moveDraft;
  async function saveMoveDetails(e:React.FormEvent){
    e.preventDefault();
    const submittedAddresses = addressDraft.current;
    setBusy(true);
    setError('');
    setMoveErrors({});
    try{
      const changes:Record<string,unknown>={};
      for(const field of ['name','phone','email','move_date','pickup_window_end'] as const){
        const previous=moveBaseline.current[field];
        if(moveDraft[field]!==previous)changes[field]=moveDraft[field];
      }
      const contacts=contactsDraft.filter(row=>row.value.trim());
      if(JSON.stringify(contacts)!==contactsBaseline.current)changes.contacts=contacts;
      // Every address that changed, or that the page asked for, is picked from Google's suggestions: none is read as text.
      const locationInputs:{address:string;placeId:string}[]=[];
      const notPicked:Record<string,string>={};
      for(const field of ['pickup','delivery'] as const){
        const changed=submittedAddresses[field] !== moveBaseline.current[field];
        if(changed){changes[field]=submittedAddresses[field];changes[`${field}_place`]=submittedAddresses[`${field}_place`];}
        const asked=pickAddresses && !!data?.unpicked?.includes(field);
        if(!asked && (!changed || !submittedAddresses[field]))continue;
        if(picked.includes(field))locationInputs.push({address:submittedAddresses[field],placeId:pickedPlaceIds.current[field]});
        else notPicked[field]='Select the address from the suggestions.';
      }
      if(Object.keys(notPicked).length){setMoveErrors(notPicked);return;}
      if(!Object.keys(changes).length && !locationInputs.length){setEditingMove(false);return;}
      const locations=await Promise.all(locationInputs.map(({address,placeId})=>browserPricingLocation(data?.google_maps_browser_key || '',address,placeId).catch(()=>null)));
      if(locations.some(location=>!location)){setMoveErrors({form:'We could not confirm an address. Please select it from the suggestions again.'});return;}
      const result=await call('/details', { ...changes, ...(locations.some(Boolean)?{pricing_locations:locations.filter(location=>location!==null)}:{}) });
      // The reply is the move and its pricing; the rest of the page (inventory, media, history) is unchanged.
      setData(previous => ({...(previous || emptyDetails()), ...result}));
      if (latestMoveDraft.current === moveDraft && addressDraft.current === submittedAddresses) setEditingMove(false);
    }catch(err){
      const failure=err as Error & {detail?: {field?:string;message?:string} | {loc?:string[];msg?:string}[]};
      const fields: Record<string,string>={};
      if(Array.isArray(failure.detail)) {
        for(const item of failure.detail) {
          const field=item.loc?.[1]?.replace(/_place$/, '');
          if(field && ['name','phone','email','move_date','pickup_window_end','pickup','delivery'].includes(field)) fields[field]=(item.msg || 'Check this field.').replace(/^Value error, /,'');
        }
      } else if(failure.detail?.field) fields[failure.detail.field]=failure.detail.message || failure.message;
      if(!Object.keys(fields).length) fields.form=failure.message;
      setMoveErrors(fields);
    }finally{
      setBusy(false);
    }
  }

  const [sections, setSections] = useState(() => ({...initialSections(), ...(bootstrap ? {move: {ready:true, loading:false, error:''}} : {})}));
  const sectionReady = (...names: PageSection[]) => names.every(name => sections[name].ready && !sections[name].error);
  const sectionRequests = useRef<Record<string, number>>({});
  const pricingLoading = sections.pricing.loading;
  const pricingLoadError = sections.pricing.error;
  async function loadSection(section: PageSection, background = false) {
    if (!session || !customerSessionActive(session)) return;
    const request = (sectionRequests.current[section] || 0) + 1;
    sectionRequests.current[section] = request;
    const revision = answerRevision.current;
    const current = () => sectionRequests.current[section] === request && customerSessionActive(session) && !answerPending.current && revision === answerRevision.current;
    setSections(previous => ({...previous, [section]: {...previous[section], loading:!background || !previous[section].ready, error:''}}));
    try {
      let next = await call(`/sections/${section}`);
      if (section === 'pricing' && current() && next.mileage_routes?.some((row: FeeRoute) => row.meters == null)) {
        try {
          if (await saveBrowserMileage(next.mileage_routes, next.google_maps_browser_key || '')) {
            next = await call('/sections/pricing');
          }
        } catch (error) { if (current()) setCalculationError((error as Error).message); }
      }
      if (!current()) return;
      setData(previous => ({...(previous || emptyDetails()), ...next}));
      // Pricing loaded again: a failed price shows from what it says now.
      if (section === 'pricing') setPriceError('');
      if (next.company_details?.color) setThemeColor(next.company_details.color);
      setSections(previous => ({...previous, [section]: {loading:false, error:'', ready:true}}));
    } catch (error) {
      if (current()) setSections(previous => ({...previous, [section]: {...previous[section], loading:false, error:(error as Error).message}}));
    }
  }
  // A discount changes only the price lines and total; a signed estimate now needs signing again.
  const [discountSaving, setDiscountSaving] = useState(false);
  const [discountError, setDiscountError] = useState('');
  // The customer's pick of a named discount for the subtotal: only the price and lines change.
  async function chooseDiscount(title: string | null) {
    setDiscountSaving(true); setDiscountError('');
    try {
      const result = await call('/customer-discount', {title});
      applyDiscount(result);
      setData(previous => previous ? {...previous, discount_choices: result.discount_choices} : previous);
    } catch (error) { setDiscountError((error as Error).message); }
    finally { setDiscountSaving(false); }
  }
  function applyDiscount(result: DiscountResult) {
    setData(previous => previous?.estimate ? {...previous,
      estimate: {...previous.estimate, price: result.price ?? previous.estimate.price, charges: result.charges},
      ...(result.tab_discounts ? {tab_discounts: result.tab_discounts} : {}),
      ...(previous.signature_status === 'signed' ? {signature_changed: true} : {})} : previous);
  }
  async function refreshDetails(background = false, retryPricing = false, initial = false) {
    if (!session || !customerSessionActive(session) || (background && answerPending.current)) return;
    if (retryPricing) { await loadSection('pricing', background); return; }
    setData(previous => previous || emptyDetails());
    // Start move details first, without making any section wait for another.
    // Each loadSection renders its own response immediately on arrival.
    const moveRequest = initial && preloadedMove.current ? Promise.resolve() : loadSection('move', background);
    const backgroundRequests = pageSections.filter(section => section !== 'move').map(section => loadSection(section, background));
    await Promise.allSettled([moveRequest, ...backgroundRequests]);
  }
  function sectionNotice(section: PageSection, label: string) {
    const state = sections[section];
    return state.loading && !state.ready ? <p role="status" className="cm-section-loading"><span className="cm-loading-spinner" aria-hidden="true" />Loading {label}...</p> : state.error ? <p role="alert" className="cm-error">Could not load {label}. <button type="button" className="cm-secondary-btn" onClick={() => void loadSection(section)}>Retry</button></p> : null;
  }

  // Signatures on the move's other open pages (signed, cancelled, ready to sign), newest first, as bubbles until closed.
  // Other changes update the page without one.
  const [moveChanges, setMoveChanges] = useState<MoveChange[]>([]);
  const updatesUnavailable = useCustomerUpdates(base, key, session, pageId, initial => refreshDetails(true, false, initial),
    ({ change, by, name }) => {
      if (SIGNATURE_CHANGES.has(change)) setMoveChanges(current => [{ id: `${Date.now()}-${Math.random()}`, change, by: by === 'team' ? 'team' : 'customer', name, at: Date.now() }, ...current]);
      if (estimateViewerOpen) {
        if (change === 'estimate_signed') { viewerSigned.current = true; setEstimateSignedElsewhere(count => count + 1); }
        else if (change === 'estimate_signature_cancelled') void syncOpenEstimate(true);
        else if (ESTIMATE_CHANGES.has(change)) void syncOpenEstimate();
      }
      if (billOfLadingOpen && BILL_OF_LADING_CHANGES.has(change)) setBillOfLadingChanged(count => count + 1);
      if (['inventory_updated', 'item_questions_answered', 'inventory_report_chosen'].includes(change)) {
        if (showInventoryList) setInventoryReload(count => count + 1);
        else setInventoryVersion(version => version + 1);
      }
    });
  const estimateResult = useRef<HTMLDivElement>(null);
  const reportMessage = useRef<HTMLParagraphElement>(null);
  const pdfMessage = useRef<HTMLParagraphElement>(null);
  const estimateFeedback = useRef<HTMLDivElement>(null);
  const previouslySaving = useRef(false);
  const lastCustomerAction = useRef<string | null>(null);
  useEffect(() => {
    const finished=previouslySaving.current && !answersSaving;
    previouslySaving.current=answersSaving;
    if(!showQuestions || (!finished && !packingError))return;
    const frame=requestAnimationFrame(()=>{
      const body=termsBody.current;
      if(!body)return;
      const behavior=window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth';
      if(packingError){body.scrollTo({top:body.scrollHeight,behavior});return;}
      const actions=[...body.querySelectorAll<HTMLElement>('[data-customer-action]')];
      const current=actions.findIndex(action=>action.dataset.customerAction===lastCustomerAction.current);
      const next=current>=0?actions[current+1]:undefined;
      lastCustomerAction.current=null;
      if(next){next.scrollIntoView({behavior,block:'center'});return;}
    });
    return ()=>cancelAnimationFrame(frame);
  },[answersSaving,packingError,showQuestions]);
  useEffect(() => {
    if(!reportNotice && !pdfError && !calculationError)return;
    const frame=requestAnimationFrame(()=>{
      const target=pdfError ? pdfMessage.current : calculationError ? estimateFeedback.current : reportMessage.current;
      target?.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'nearest'});
    });
    return ()=>cancelAnimationFrame(frame);
  },[reportNotice,pdfError,calculationError]);
  const wait=Math.max(0,Math.ceil((resendAt-clock)/1000));

  const paletteStyle = useMemo(() => {
    let c = (themeColor || '#214c3e').replace('#', '');
    if (c.length === 3) c = c.split('').map(x => x + x).join('');
    const r = parseInt(c.slice(0, 2), 16) / 255 || 0;
    const g = parseInt(c.slice(2, 4), 16) / 255 || 0;
    const b = parseInt(c.slice(4, 6), 16) / 255 || 0;
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    let h = 0, s = 0, l = (max + min) / 2;
    if (max !== min) {
      const d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      switch (max) {
        case r: h = (g - b) / d + (g < b ? 6 : 0); break;
        case g: h = (b - r) / d + 2; break;
        case b: h = (r - g) / d + 4; break;
      }
      h = Math.round(h * 60);
    }
    s = Math.round(s * 100);
    l = Math.round(l * 100);
    return {
      '--cm-primary': themeColor || '#214c3e',
      '--cm-primary-hover': `hsl(${h}, ${Math.min(100, s + 10)}%, ${Math.max(12, l - 8)}%)`,
      '--cm-primary-dark': `hsl(${h}, ${Math.min(100, s + 15)}%, ${Math.max(8, l - 16)}%)`,
      '--cm-tint': `hsl(${h}, ${Math.min(45, Math.round(s * 0.45))}%, 96%)`,
      '--cm-tint-strong': `hsl(${h}, ${Math.min(40, Math.round(s * 0.4))}%, 91%)`,
      '--cm-tint-hover': `hsl(${h}, ${Math.min(45, Math.round(s * 0.45))}%, 93%)`,
      '--cm-border': `hsl(${h}, ${Math.min(30, Math.round(s * 0.35))}%, 80%)`,
      '--cm-border-soft': `hsl(${h}, ${Math.min(25, Math.round(s * 0.3))}%, 88%)`,
      '--cm-text': `hsl(${h}, ${Math.min(40, Math.round(s * 0.5))}%, 15%)`,
      '--cm-text-muted': `hsl(${h}, ${Math.min(25, Math.round(s * 0.35))}%, 38%)`,
    } as React.CSSProperties;
  }, [themeColor]);

  // The estimate's steps: one source for the page's step list and for the assistant.
  const flow = (() => {
    const hasInventory = !!inventorySummary?.items;
    const servicesDone = !!inventorySummary?.items && data?.unanswered_questions?.length === 0;
    const signed = data?.signature_status === 'signed';
    // The Bill of Lading step, when the company has one: signed after the estimate.
    const billOfLading = data?.bill_of_lading;
    const nextStep = !hasInventory ? 1 : !servicesDone ? 2 : !signed ? 3 : billOfLading && !billOfLading.signed ? 4 : 0;
    const sparkBusy = !!data?.spark && data.spark.status !== 'completed' && data.spark.status !== 'failed';
    const servicesUnavailable = pricingLoading || !!pricingLoadError || !sectionReady('pricing') || !(data?.extra_stops || data?.elevator || data?.long_carry || data?.stairs || data?.storage || data?.shuttle || data?.packing_items?.length || data?.packing_package || data?.item_questions?.length);
    const estimateUnavailable = !data?.estimate || data.spark?.status !== 'completed' || pdfBusy || answersSaving || calculatingPrice || busy || pricingLoading || !!pricingLoadError;
    const estimateBusy = pdfBusy ? 'Preparing PDF...' : sparkBusy ? 'Analyzing inventory...' : calculatingPrice ? 'Updating price...' : answersSaving ? 'Saving...' : pricingLoading || busy ? 'Loading...' : '';
    return { hasInventory, servicesDone, signed, billOfLading, nextStep, servicesUnavailable, estimateUnavailable, estimateBusy };
  })();
  function openServices() {
    if (!data) return;
    setPackingSelection(Object.fromEntries(data.packing_items.filter(item => item.selected).map(item => [item.id, item.selected_service || ''])));
    setShuttleAnswer(data.shuttle?.unknown ? 'unknown' : data.shuttle?.answer ?? null); setShuttleMissing(false);
    setStorageDate(data.storage?.available_date || ''); setStorageMissing(false);
    setStopsIncomplete({});setStopsMissing(false);
    setElevatorAnswers(Object.fromEntries((data.elevator?.locations || []).map(row => [row.location,row.unknown ? 'unknown' : row.uses_elevator]))); setElevatorMissing(false);
    setCarryAnswers(Object.fromEntries((data.long_carry?.locations || []).map(row => [row.location,row.unknown && row.acknowledged ? 'unknown' : row.distance_feet]))); setCarryMissing(false);
    setStairsAnswers(Object.fromEntries((data.stairs?.locations || []).map(row => [row.location, row.unknown ? 'unknown' : row.flights]))); setStairsMissing(false);
    setPackingStep(pricingSteps[0] || 'items');
    setPackingSection('service');
    takeSavedPackageSelection(data.packing_package?.selection);
    setPackingError('');
    setTermsStep(0);
    setTermsValidationAttempt(0);
    setShowQuestions(true);
  }
  // The assistant (BoxBot), on customer and rep pages, when api-config.js turns it on (see moveAssistant/assistantClient.ts).
  const [assistant] = useState(assistantConfig);
  const assistantSteps: AssistantStep[] = (() => {
    const state = (step: number, done: boolean): AssistantStep['state'] => done ? 'done' : flow.nextStep === step ? 'current' : 'todo';
    const status = (step: number, done: boolean, pending = 'Action required') => done ? 'Completed' : flow.nextStep === step ? pending : 'Not started';
    return [
      { id: 'inventory', label: 'Inventory', state: state(1, flow.hasInventory), status: status(1, flow.hasInventory), available: sectionReady('inventory') },
      { id: 'services', label: 'Extra services', state: state(2, flow.servicesDone), status: status(2, flow.servicesDone), available: !flow.servicesUnavailable },
      { id: 'estimate', label: 'Estimate', state: state(3, flow.signed), status: status(3, flow.signed, data?.signature_status === 'changed' ? 'Changed - sign again' : 'Action required'),
        available: !flow.estimateUnavailable, busy: flow.estimateBusy || undefined },
      ...(flow.billOfLading ? [{ id: 'bill_of_lading' as const, label: 'Bill of Lading', state: state(4, flow.billOfLading.signed), status: status(4, flow.billOfLading.signed), available: flow.signed }] : []),
    ];
  })();
  function assistantScreen(type: PageScreen) {
    if (type === 'open_inventory') setShowInventoryList(true);
    else if (type === 'open_services') openServices();
    else if (type === 'open_estimate') void openEstimate();
    else if (type === 'open_bill_of_lading') setBillOfLadingOpen(true);
    else if (type === 'upload_files') filePicker.current?.click();
  }
  // BoxBot opens the page's own signing windows; the customer signs there.
  function assistantBotAction(action: BotAction) {
    if (action.type === 'open_signing') void openEstimate(false, action.signatureId);
    else if (action.type === 'open_bol_signing') setBillOfLadingOpen(true);
  }
  // The main phone or email changed in the chat, which ended the page's sessions: verify again, with the new contacts.
  function assistantReverify() {
    expireCustomerSession(session);
    setVerifyRound(round => round + 1);
    setError('Your contact details changed. Please verify with your new phone or email.');
  }
  async function startReport() {
    if (!data) return;
    const hasVideo = (data.editable_files || data.files).some(file => file.content_type?.startsWith('video/'));
    reportStartPending.current = true;
    setStartingReport(true);
    setReportState('running');
    setReportNotice('');
    try {
      await call('/generate-inventory-report', {});
      setReportState('done');
      setReportNotice(hasVideo
        ? "Your video inventory report usually takes 5 to 15 minutes. Return to this page to check when it's ready."
        : "Your report combines your files and saved list into one inventory and estimate.");
      void refreshDetails();
    } catch (err) {
      setReportState('idle');
      setError((err as Error).message);
    } finally {
      reportStartPending.current = false;
      setStartingReport(false);
    }
  }

  return (
    <div className="customer-move" style={paletteStyle}>
      <CustomerChangeBubbles items={moveChanges} repPage={repPage} onDismiss={id => setMoveChanges(current => current.filter(item => item.id !== id))} onClear={() => setMoveChanges([])} />
      <div className="cm-wrap">
        {!repPage && (data?.link_sms || linkSms) && (
          <p role="status" className="cm-link-sms-notice">
            We sent a text message to your phone{(data?.link_sms || linkSms)?.phone_last4 ? ` ending in ${(data?.link_sms || linkSms)?.phone_last4}` : ''} with a link to this page. You can use it to return anytime.
          </p>
        )}
        {!repPage && (data?.link_email || linkEmail) && (
          <p role="status" className="cm-link-sms-notice">
            We sent an email{(data?.link_email || linkEmail)?.email_hint ? ` to ${(data?.link_email || linkEmail)?.email_hint}` : ''} with a link to this page. You can use it to return anytime.
          </p>
        )}
        {!session ? (<>
          {verifyCompany && <CompanyHeader details={verifyCompany} />}
          <section className="cm-verify">
            <div className="cm-eyebrow">WELCOME</div>
            <h1>Let's get your<br/>move underway.</h1>
            <p>{repPage ? 'Verify with the assigned rep or company phone to open this move.' : "First, verify it's you. We'll send a code to the phone or email you provided."}</p>
            {error && <div role="alert" className="cm-error">{error}</div>}
            <fieldset>
              <legend>Where should we send your code?</legend>
              {options.map(option => (
                <label key={optionKey(option)}>
                  <input type="radio" name="channel" value={optionKey(option)} checked={channel===optionKey(option)} disabled={busy} onChange={()=>{setChannel(optionKey(option));setSent(false);}}/>
                  {option.label || (option.channel==='sms' ? 'Text message' : 'Email')} <span>{option.destination}</span>
                </label>
              ))}
            </fieldset>
            {repPage && options.length === 0 && <p role="status">No rep or company phone is configured. Add a phone number in the CRM to verify this page.</p>}
            {!sent ? (
              <button className="slds-button cm-primary" disabled={busy||!channel||!key} onClick={()=>void send()}>{busy?'Sending...':'Send verification code'}</button>
            ) : (
              <form onSubmit={e=>{e.preventDefault();void verify();}}>
                <label className="cm-code">Enter your 6-digit code<input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,''))}/></label>
                <button className="slds-button cm-primary" disabled={busy||code.length!==6}>{busy?'Checking...':'View my move'}</button>
                <button type="button" className="slds-button cm-text-button" disabled={busy||wait>0} onClick={()=>void send()}>{wait?`Send again in ${wait}s`:'Send a new code'}</button>
              </form>
            )}
            <small className="cm-private">Your information is private. No account or password needed.</small>
          </section>
        </>) : !data ? (
          <div>
            {error ? <>
              <p className="cm-error" role="alert">{error}</p>
              <button type="button" className="cm-secondary-btn" disabled={busy} onClick={() => void refreshDetails()}>Retry loading your move</button>
            </> : <p role="status">Opening your move...</p>}
          </div>
        ) : (
          <>
            <CompanyHeader details={data.company_details} fallbackName={data.company} />
            {assistant && sections.move.ready && (
              <MoveAssistant key={session} config={assistant} audience={repPage ? 'rep' : 'customer'} headers={headers} steps={assistantSteps}
                hidden={showInventoryList || showQuestions || estimateViewerOpen || billOfLadingOpen || pickAddresses}
                onScreen={assistantScreen} onBotAction={assistantBotAction} onReplied={() => { if (updatesUnavailable) void refreshDetails(true); }}
                onSessionEnded={() => expireCustomerSession(session)} onReverify={assistantReverify}
                move={{
                  accessId: accessId || '',
                  company: { name: data.company_details?.name || data.company || 'Your moving team', phone: data.company_details?.phone || '', logo: data.company_details?.logo },
                  readOnly,
                }} />
            )}

            <section className="cm-two-col cm-intro">
              <div>
                <div className="cm-eyebrow">LET'S MAKE YOUR NEXT MOVE EASIER</div>
                <h1>{data.name ? `Hi ${data.name.split(' ')[0]},` : 'Welcome'}<br/>you're in the right place.</h1>
                <p>Share a little more about your home.<br/>We'll take care of the estimate.</p>
              </div>
              <section className="cm-card cm-route">
                {sectionNotice('move', 'move details')}
                <div className="cm-route-header">
                  <div className="cm-eyebrow">YOUR MOVE</div>
                  <div className="cm-route-actions-top">
                    <button type="button" className="slds-button cm-refresh-btn" aria-label="Refresh move details" title="Refresh move details" disabled={busy || sections.move.loading} onClick={()=>void loadSection('move')}>&#8635;</button>
                    {!editingMove && (
                      <button type="button" className="slds-button cm-edit-button" disabled={!sections.move.ready || readOnly} onClick={startEditMove}>Edit</button>
                    )}
                  </div>
                </div>

                {!editingMove ? (
                  <>
                    <h2>{!sections.move.ready ? 'Your move' : data.move_date?new Date(data.move_date.slice(0,10)+'T12:00:00').toLocaleDateString('en-US',{month:'long',day:'numeric',year:'numeric'}):'Date to be confirmed'}</h2>
                    <ol>{[{address:data.pickup,type:'pickup'},...data.stops,{address:data.delivery,type:'delivery'}].map((stop,i)=><li key={i} className={i > 0 && i <= data.stops.length ? "cm-editable-stop" : undefined} onClick={i > 0 && i <= data.stops.length ? openExtraStops : undefined} title={i > 0 && i <= data.stops.length ? "Click to edit additional stops" : undefined}><small>{stop.type==='pickup'?'Pickup':stop.type==='delivery'?'Delivery':'Stop'}</small><strong>{stop.address||'—'}</strong></li>)}</ol>
                    <div className="cm-contact"><strong>{data.name}</strong><span>{data.phone}</span>{(data.contacts||[]).filter(row=>row.kind==='phone').map(row=><span key={row.id}>{row.value}</span>)}<span>{data.email}</span>{(data.contacts||[]).filter(row=>row.kind==='email').map(row=><span key={row.id}>{row.value}</span>)}</div>
                  </>
                ) : (
                  <form className="cm-route-edit" noValidate onSubmit={saveMoveDetails}>
                    <label>
                      Pickup Date
                      <input type="date" value={moveDraft.move_date} aria-invalid={!!moveErrors.move_date} aria-describedby={moveErrors.move_date ? 'move-move_date-error' : undefined} onChange={e=>{clearMoveError('move_date');const value=e.target.value;setMoveDraft(prev=>({...prev,move_date:value,pickup_window_end:value===prev.move_date?prev.pickup_window_end:''}));}} />
                      {moveErrors.move_date && <small id="move-move_date-error" className="cm-field-error" role="alert">{moveErrors.move_date}</small>}
                    </label>
                    <label>
                      Pickup window ends (optional)
                      <input type="date" value={moveDraft.pickup_window_end} min={moveDraft.move_date || undefined} disabled={!moveDraft.move_date} aria-invalid={!!moveErrors.pickup_window_end} aria-describedby={moveErrors.pickup_window_end ? 'move-pickup_window_end-error' : undefined} onChange={e=>{clearMoveError('pickup_window_end');const value=e.target.value;setMoveDraft(prev=>({...prev,pickup_window_end:value}));}} />
                      {moveErrors.pickup_window_end && <small id="move-pickup_window_end-error" className="cm-field-error" role="alert">{moveErrors.pickup_window_end}</small>}
                    </label>
                    {promptField && <p role="status" className="cm-pick-addresses">Please select your addresses from the suggestions so we can price your move.</p>}
                    <CustomerAddressInput label="Pickup address" error={moveErrors.pickup} apiKey={data.google_maps_browser_key || ''} initialValue={data.pickup || ''} disabled={busy} prompt={promptField === 'pickup'} needsPick={pickAddresses && !!data.unpicked?.includes('pickup') && !picked.includes('pickup')}
                      onSelect={(_, placeId) => { pickedPlaceIds.current.pickup = placeId; setPicked(previous => [...previous, 'pickup']); }}
                      onChange={(text, place) => { clearMoveError('pickup'); setPicked(previous => previous.filter(field => field !== 'pickup')); addressDraft.current = { ...addressDraft.current, pickup: text, pickup_place: place }; }} />
                    <CustomerAddressInput label="Delivery address" error={moveErrors.delivery} apiKey={data.google_maps_browser_key || ''} initialValue={data.delivery || ''} disabled={busy} prompt={promptField === 'delivery'} needsPick={pickAddresses && !!data.unpicked?.includes('delivery') && !picked.includes('delivery')}
                      onSelect={(_, placeId) => { pickedPlaceIds.current.delivery = placeId; setPicked(previous => [...previous, 'delivery']); }}
                      onChange={(text, place) => { clearMoveError('delivery'); setPicked(previous => previous.filter(field => field !== 'delivery')); addressDraft.current = { ...addressDraft.current, delivery: text, delivery_place: place }; }} />
                    {data.stops.length > 0 && (
                      <ol aria-label="Saved additional stops">
                        {data.stops.map((stop, index) => (
                          <li key={`${index}:${stop.address}`} className="cm-editable-stop" onClick={openExtraStops} title="Click to edit additional stops" tabIndex={0} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); openExtraStops(); } }}>
                            <small>{stop.type === 'pickup' ? 'Additional pickup stop' : stop.type === 'delivery' ? 'Additional delivery stop' : 'Additional stop'}</small>
                            <strong>{stop.address}</strong>
                          </li>
                        ))}
                      </ol>
                    )}
                    <label>
                      Full Name
                      <input type="text" value={moveDraft.name} aria-invalid={!!moveErrors.name} aria-describedby={moveErrors.name ? 'move-name-error' : undefined} onChange={e=>{clearMoveError('name');setMoveDraft(prev=>({...prev,name:e.target.value}));}} />
                      {moveErrors.name && <small id="move-name-error" className="cm-field-error" role="alert">{moveErrors.name}</small>}
                    </label>
                    <label>
                      Phone Number (required)
                      <input type="tel" required value={moveDraft.phone} aria-invalid={!!moveErrors.phone} aria-describedby={moveErrors.phone ? 'move-phone-error' : undefined} onChange={e=>{clearMoveError('phone');setMoveDraft(prev=>({...prev,phone:e.target.value}));}} />
                      {moveErrors.phone && <small id="move-phone-error" className="cm-field-error" role="alert">{moveErrors.phone}</small>}
                    </label>
                    {contactInputs('phone')}
                    <label>
                      Email Address (optional)
                      <input type="email" value={moveDraft.email} aria-invalid={!!moveErrors.email} aria-describedby={moveErrors.email ? 'move-email-error' : undefined} onChange={e=>{clearMoveError('email');setMoveDraft(prev=>({...prev,email:e.target.value}));}} />
                      {moveErrors.email && <small id="move-email-error" className="cm-field-error" role="alert">{moveErrors.email}</small>}
                    </label>
                    {contactInputs('email')}
                    <div className="cm-route-actions">
                      {moveErrors.form && <p className="cm-field-error" role="alert">{moveErrors.form}</p>}
                      <button type="submit" className="slds-button cm-save-btn" disabled={busy}>Save changes</button>
                      {!pickAddresses && <button type="button" className="slds-button cm-cancel-btn" disabled={busy} onClick={()=>setEditingMove(false)}>Cancel</button>}
                    </div>
                  </form>
                )}
              </section>
            </section>
            {error&&<div className="cm-error" role="alert">{error}</div>}
            {updatesUnavailable && <p role="status">Live updates are disconnected. Use Refresh move details to check for changes.</p>}
            {data.spark?.update_error && <p role="alert">{data.spark.update_error}</p>}
            <div className="cm-actions-stack cm-actions-row">
              <section className="cm-card cm-upload">
                <div className="cm-eyebrow">SHOW US WHAT'S MOVING</div>
                <h2>Add files, a list, or request a virtual estimate.</h2>
                <p>Upload photos, videos, or documents, create an item list, or schedule a live virtual walkthrough with our team.</p>
                <p>Your saved item list and uploaded media stay together. Generate one report to combine both into your inventory and estimate.</p>
                <div className="cm-inventory-actions">
                  <button type="button" className="slds-button cm-add-list-button" disabled={!sectionReady('inventory')} onClick={() => setShowInventoryList(true)}>{!sectionReady('inventory') ? 'Loading inventory...' : readOnly ? 'View inventory' : inventorySummary?.items ? 'Update inventory' : 'Add a list'}</button>
                  <button type="button" className="slds-button cm-add-list-button" disabled={busy || !photosRestored || readOnly} onClick={() => filePicker.current?.click()} aria-busy={files.some(f => f.status === 'Uploading')}>{files.some(f => f.status === 'Uploading') ? 'Uploading...' : 'Upload files'}</button>
                  <button type="button" className="slds-button cm-add-list-button" disabled={!sectionReady('media') || readOnly} onClick={() => meetingDialog.current?.showModal()}>Virtual estimate</button>
                  <input ref={filePicker} type="file" multiple hidden disabled={busy || !photosRestored || readOnly} onChange={e=>{void choose(e.target.files);e.target.value='';}}/>
                  {files.some(f => f.status === 'Try again') && <button className="slds-button cm-primary cm-upload-btn" disabled={busy} onClick={()=>void upload()}>Retry upload</button>}
                </div>
                <div className="cm-file-list">
                  {files.filter(item => item.status !== 'Uploaded').map(item => (
                    <article key={item.id}>
                      {item.preview && <img src={item.preview} alt="" />}
                      <div>
                        <strong>{item.file.name}</strong>
                        <small role="status">{item.status}{item.status==='Uploading'?` ${item.progress}%`:''}</small>
                        {item.error && <small role="alert" style={{color:'#974327'}}>{item.error}</small>}
                        <progress max={100} value={item.progress} aria-label={`${item.file.name} upload progress`} />
                      </div>
                      {item.status!=='Uploaded' && !busy && <button className="slds-button" aria-label={`Remove ${item.file.name}`} onClick={()=>{ void removePhoto(accessId || '', item.id).then(()=>setFiles(prev=>prev.filter(f=>f.id!==item.id))).catch(()=>setError('Could not remove this pending file.')); }}>x</button>}
                    </article>
                  ))}
                </div>
                {sectionNotice('inventory', 'inventory')}
                {sectionReady('inventory') && inventorySummary ? <section className="cm-saved-list-summary cm-saved-list-clickable" role="button" tabIndex={0} aria-label="Open your item list" onClick={() => setShowInventoryList(true)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setShowInventoryList(true); } }}>
                  <div>
                    <strong>Your item list</strong>
                    <span>{inventorySummary.items} items &middot; {inventorySummary.pieces} pieces &middot; {inventorySummary.boxes} boxes &middot; {inventorySummary.cuft.toLocaleString(undefined, { maximumFractionDigits: 2 })} cu ft</span>
                  </div>
                </section> : null}
                {sectionNotice('media', 'media')}
                <ReportFileGallery newFileIds={(data.editable_files || data.files).filter(file => !(data.report_history?.find(report => report.current)?.files || []).some(previous => previous.id === file.id)).map(file => file.id)} files={data.editable_files || data.files} loadPreview={async id => { const response = await fetch(`${base}/file-preview/${encodeURIComponent(id)}`, { headers, cache: 'no-store' }); return response.ok ? (await response.json()).url : null; }} onRemove={removeReportFile} disabled={!sectionReady('media') || busy || reportState === 'running' || readOnly} />
                {data.walkthrough && <div className="cm-meeting-summary">
                  <div><strong>Virtual estimate</strong><span>{meetingTime(data.walkthrough)}</span><small>{({requested:'Requested',scheduled:'Confirmed',completed:'Completed',cancelled:'Cancelled'} as Record<string,string>)[data.walkthrough.status] || data.walkthrough.status}</small></div>
                  <div className="cm-walkthrough-actions">
                    {data.walkthrough.status === 'scheduled' && data.participant_url && <a className="cm-primary" href={data.participant_url} target="_blank" rel="noopener noreferrer">Join walkthrough</a>}
                    <button type="button" className="cm-secondary-btn" disabled={readOnly} onClick={() => { setAvailability(''); setRescheduling(true); meetingDialog.current?.showModal(); }}>{['requested','scheduled'].includes(data.walkthrough.status) ? 'Reschedule' : 'Schedule'}</button>
                  </div>
                </div>}

                {/* A report runs on media; a list alone is priced when the inventory's Done is clicked. */}
                {(data.editable_files || data.files).length > 0 && (
                  <div className="cm-spark-box">
                    <p className="cm-report-includes"><strong>Next report:</strong> {(data.editable_files || data.files).length} media file{(data.editable_files || data.files).length === 1 ? '' : 's'}{inventorySummary?.items ? ' + current inventory list' : ''}</p>
                    <button
                      type="button"
                      className="slds-button cm-primary cm-spark-btn"
                      disabled={!sectionReady('inventory', 'media') || busy || startingReport || data.spark?.status === 'queued' || data.spark?.status === 'running' || files.some(file => file.status !== 'Uploaded') || readOnly}
                      onClick={() => {
                        if (reportStartPending.current || data.spark?.status === 'queued' || data.spark?.status === 'running') return;
                        // A new report replaces the items the last media report made (the customer's own stay): asked first when there are some.
                        if (data.report_history?.some(report => report.status === 'completed' && report.source !== 'manual')) setConfirmRebuild(true);
                        else void startReport();
                      }}
                    >
                      {startingReport ? 'Starting report...' : data.spark?.status === 'queued' || data.spark?.status === 'running' ? 'Report running...' : data.spark ? 'Update report & estimate' : 'Generate report & get estimate'}
                    </button>
                    {reportNotice && <p ref={reportMessage} role="status" className="cm-spark-notice">{reportNotice}</p>}
                    {!reportNotice && (data.spark?.status === 'queued' || data.spark?.status === 'running') && data.files.some(file => file.content_type?.startsWith('video/')) && <p role="status" className="cm-spark-notice">Your video inventory report usually takes 5 to 15 minutes. Return to this page to check when it's ready.</p>}
                  </div>
                )}
              </section>

              <dialog ref={meetingDialog} className="cm-meeting-dialog" aria-labelledby="cm-meeting-title">
                <button type="button" className="cm-meeting-close" aria-label="Close scheduling" onClick={() => meetingDialog.current?.close()}>&times;</button>
                <div className="cm-walkthrough-header">
                  <div>
                    <div className="cm-eyebrow">LIVE VIDEO WALKTHROUGH</div>
                    <h2 id="cm-meeting-title">Virtual estimate</h2>
                    <p className="cm-walkthrough-sub">Walk us through your home from your phone. Our team will help you plan what comes next.</p>
                  </div>
                  {data.walkthrough && (
                    <span className="cm-meeting-status">
                      {({requested:'Requested',scheduled:'Approved',completed:'Completed',cancelled:'Cancelled'} as Record<string,string>)[data.walkthrough.status]||data.walkthrough.status}
                    </span>
                  )}
                </div>
                {error && <p className="cm-error" role="alert">{error}</p>}
                {data.walkthrough && !rescheduling ? (
                  <div className="cm-walkthrough-body">
                    <p className="cm-meeting-time">{meetingTime(data.walkthrough)}</p>
                    <div className="cm-walkthrough-actions">
                      {data.walkthrough.status==='scheduled' && data.participant_url && (
                        <a className="cm-primary" href={data.participant_url} target="_blank" rel="noopener noreferrer">Join video walkthrough</a>
                      )}
                      {['requested','scheduled'].includes(data.walkthrough.status) && (
                        <button type="button" className="cm-secondary-btn" disabled={readOnly} onClick={()=>{setAvailability('');setRescheduling(true);}}>Reschedule</button>
                      )}
                    </div>
                  </div>
                ) : (
                  <form className="cm-walkthrough-form" onSubmit={e=>{e.preventDefault();void walkthrough();}}>
                    <MeetingTimePicker onChange={setAvailability} availabilityUrl={base+"/availability"} linkKey={key} session={session} moveDate={data.move_date || null} />
                    <div className="cm-walkthrough-form-actions">
                      <button className="slds-button cm-primary" disabled={busy||!availability.trim()}>{rescheduling?'Request new time':'Schedule video walkthrough'}</button>
                      {rescheduling && (
                        <button type="button" className="cm-secondary-btn" disabled={busy} onClick={()=>setRescheduling(false)}>Cancel</button>
                      )}
                    </div>
                    {requested && <p role="status" className="cm-walkthrough-notice">Request saved.</p>}
                  </form>
                )}
              </dialog>
            </div>

            {pickAddresses ? <div className="cm-estimate cm-estimate-full"><span className="cm-estimate-eyebrow">Your estimate</span><p>{promptField ? 'Select your pickup and delivery addresses above to see your estimate.' : 'Click Save changes above to see your estimate.'}</p></div> : <div className="cm-estimate cm-estimate-full">
              {sectionNotice('volume', 'volume')}
              <div className="cm-estimate-top">
                <div className="cm-estimate-main-info" ref={estimateResult} aria-live="polite">
                  {!sections.pricing.ready && !data.estimate ? <>
                    <span className="cm-estimate-eyebrow">Your estimate</span>
                    {!pricingLoadError && <p role="status" className="cm-section-loading"><span className="cm-loading-spinner" aria-hidden="true" />Loading your estimate...</p>}
                  </> : data.estimate ? <>
                    <span className="cm-estimate-eyebrow" style={{marginBottom: 12}}>Your estimate</span>
                    <div className="cm-estimate-summary">
                      <div className="cm-estimate-detail-item">
                        <span>Price</span>
                        <div className="cm-price-refresh-row">
                          <strong>{new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(Number(data.estimate.price))}</strong>
                          <button type="button" className="cm-price-refresh" aria-label={calculatingPrice ? 'Recalculating price' : 'Recalculate price'} title={calculatingPrice ? 'Recalculating price...' : 'Recalculate price'} aria-busy={calculatingPrice}
                            disabled={calculatingPrice || answersSaving || busy || pricingLoading || reportState === 'running' || data.spark?.status === 'running' || data.spark?.status === 'queued' || readOnly}
                            onClick={() => void recalculatePrice()}>
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M23 4v6h-6"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
                          </button>
                        </div>
                      </div>
                      <div className="cm-estimate-detail-item">
                        <span>Inventory volume</span>
                        <strong>{Math.ceil(Number(data.estimate.cuft)).toLocaleString()} cu ft</strong>
                      </div>
                      {!!data.estimate.minimum_cuft && <div className="cm-estimate-detail-item">
                        <span>Minimum billable volume</span>
                        <strong>{data.estimate.minimum_cuft.toLocaleString()} cu ft</strong>
                      </div>}
                    </div>
                    {!!data.estimate.minimum_cuft && Number(data.estimate.cuft) <= data.estimate.minimum_cuft && <p className="cm-minimum-volume-note">
                      Your estimate includes transportation for up to <strong>{data.estimate.minimum_cuft.toLocaleString()} cu ft</strong>, the minimum billable volume for this move. A smaller inventory does not reduce the minimum transportation charge. Additional volume or services may change the total.
                    </p>}
                    {data.estimate.charges?.some(charge => charge.pending) && <p role="status">Partial estimate: pending charges are not included in this total. See the errors beside those charges below.</p>}
                  </> : <>
                    <span className="cm-estimate-eyebrow">Your estimate</span>
                  <strong>{data.spark?.status==='running'||data.spark?.status==='queued'?'Calculating your estimate...':data.spark?.status==='completed'&&inventorySummary?.items?'Your report is ready. Pricing is pending.':'Start by adding your inventory.'}</strong>
                  <p className="cm-estimate-desc">{data.spark?.status==='running'||data.spark?.status==='queued'?'Analyzing your uploaded photos and videos to calculate volume and pricing...':data.spark?.status==='completed'&&inventorySummary?.items?(priceProblem?(repPage?priceProblem:'We are working on your price and will get back to you shortly.'):'Your report is ready. We still need to finish preparing your inventory and estimate. Any available service questions are shown below.'):data.files.length?'Your files have been received. Your inventory and estimate are being prepared.':'Add photos or request a video walkthrough to help us prepare your estimate.'}</p>
                  </>}
                  {sections.pricing.ready && !data.estimate && data.spark?.status === 'completed' && !!inventorySummary?.items && <button
                    type="button"
                    className="cm-secondary-btn cm-rerate-btn"
                    aria-busy={calculatingPrice}
                    disabled={calculatingPrice || answersSaving || busy || pricingLoading || reportState === 'running' || readOnly}
                    onClick={() => void recalculatePrice()}
                  >{calculatingPrice ? 'Getting your price...' : 'Get price'}</button>}
                </div>
              </div>
              <div ref={estimateFeedback}>
              {pricingLoadError && <p role="alert">We couldn't load your estimate. <button type="button" className="cm-secondary-btn" disabled={pricingLoading} onClick={() => void loadSection('pricing')}>Try again</button></p>}
              {calculationError && <p role="alert">{calculationError}</p>}
              </div>
              {(() => {
                const { hasInventory, servicesDone, signed, billOfLading, nextStep } = flow;
                // Only the first unfinished step gets the big call-to-action; the others show a small text action.
                const status = (step: number, done: boolean, pending = 'Action required') => <small className="cm-flow-status">{done ? 'Completed' : nextStep === step ? pending : 'Not started'}</small>;
                // A busy label replaces the action and shows a spinner instead of the arrow.
                const action = (step: number, label: string, ctaLabel: string, busyLabel = '') => {
                  const current = nextStep === step;
                  const icon = busyLabel
                    ? <svg className="cm-flow-spinner" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-9-9"/></svg>
                    : <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{current ? <path d="M5 12h14M13 6l6 6-6 6"/> : <path d="m9 6 6 6-6 6"/>}</svg>;
                  return <span className={`${current ? 'cm-flow-action' : 'cm-flow-link'}${busyLabel ? ' is-busy' : ''}`} aria-live="polite">{busyLabel || (current ? ctaLabel : label)}{icon}</span>;
                };
                return <ol className={`cm-estimate-flow${billOfLading ? ' has-four' : ''}`} aria-label="Complete your estimate">
                <li><button type="button" className={`cm-flow-step${nextStep === 1 ? ' is-current' : ''}`} disabled={!sectionReady('inventory')} onClick={() => setShowInventoryList(true)}><span className="cm-flow-head"><span className="cm-flow-number">1</span><span className="cm-flow-label">Inventory{status(1, hasInventory)}</span>{sectionReady('inventory') && <CompletionIcon complete={hasInventory} label={hasInventory ? 'Inventory added' : 'Inventory missing'}/>}</span>{action(1, readOnly ? 'View' : hasInventory ? 'Edit' : 'Add', readOnly ? 'View' : 'Add', !sectionReady('inventory') ? 'Loading...' : '')}</button></li>
                <li>
                  <button
                    type="button"
                    className={`cm-flow-step${nextStep === 2 ? ' is-current' : ''}`}
                    disabled={flow.servicesUnavailable}
                    onClick={openServices}
                  >
                    <span className="cm-flow-head"><span className="cm-flow-number">2</span><span className="cm-flow-label">Extra services{status(2, servicesDone)}</span>
                    {sectionReady('pricing') && <CompletionIcon complete={servicesDone} label={servicesDone ? 'All required service answers complete' : answersSaving ? 'Saving service answers' : 'Required service answers missing'}/>}</span>
                    {action(2, readOnly ? 'View' : servicesDone ? 'Edit' : 'Add', readOnly ? 'View' : 'Add', answersSaving ? 'Saving...' : pricingLoading || !sectionReady('pricing') ? 'Loading...' : '')}
                  </button>
                </li>
                <li><button type="button" className={`cm-flow-step${nextStep === 3 ? ' is-current' : ''}`} disabled={flow.estimateUnavailable} onClick={() => void openEstimate()}><span className="cm-flow-head"><span className="cm-flow-number">3</span><span className="cm-flow-label">Estimate{status(3, signed, data.signature_status === 'changed' ? 'Changed - sign again' : 'Action required')}</span>{sectionReady('pricing') && <CompletionIcon complete={signed} label={signed ? 'Current estimate signed' : 'Signature required'}/>}</span>{action(3, signed ? 'View' : data.signature_status === 'changed' ? 'Re-sign' : 'Sign', data.signature_status === 'changed' ? 'Re-sign' : 'Sign',
                  flow.estimateBusy)}</button></li>
                {billOfLading && <li><button type="button" className={`cm-flow-step${nextStep === 4 ? ' is-current' : ''}`} disabled={!signed} onClick={() => setBillOfLadingOpen(true)}><span className="cm-flow-head"><span className="cm-flow-number">4</span><span className="cm-flow-label">Bill of Lading{status(4, billOfLading.signed)}</span>{signed && <CompletionIcon complete={billOfLading.signed} label={billOfLading.signed ? 'Bill of Lading signed' : 'Signature required'}/>}</span>{action(4, billOfLading.signed ? 'View' : 'Sign', 'Sign')}</button></li>}
              </ol>;
              })()}
              {data.signature_status === 'signed' && <small className="cm-estimate-button-status" role="status">Signed - current estimate</small>}
              {repPage && data.signature_status === 'signed' && data.signature_changed && <p className="cm-signature-changed" role="status">Changes were made after this estimate was signed.</p>}
              {billOfLadingOpen && <BillOfLadingViewer changedElsewhere={billOfLadingChanged} base={base} headers={headers} customerName={data.name || ''} filename={pdfName('Bill of Lading')}
                onSigned={() => setData(previous => previous ? {...previous, bill_of_lading: {signed: true}} : previous)} onSpotSigned={showBillOfLadingSignature} onClose={() => setBillOfLadingOpen(false)} />}
              {repPage && data.price_sheet && <p className="cm-price-sheet">Price sheet: <a href={data.price_sheet.url} target="_blank" rel="noopener noreferrer">{data.price_sheet.name}</a>{data.price_sheet.earlier_version ? ' (the earlier version this job keeps)' : ''}</p>}
              {repPage && data.price_sheet && <p className="cm-price-sheet">{data.price_sheet.signed
                ? `This price sheet is locked while the estimate is signed. If the signature is removed, it stays valid for ${data.price_sheet.valid_days} days from the removal.`
                : `This price sheet is valid for ${data.price_sheet.valid_days} days${data.price_sheet.valid_until ? `, until ${new Date(data.price_sheet.valid_until).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })}` : ''}.`}</p>}
              {repPage && data.price_sheet?.current && <button type="button" className="cm-secondary-btn" disabled={usingCurrentSheet || calculatingPrice || readOnly} onClick={() => void switchToCurrentPriceSheet()}>{usingCurrentSheet ? 'Switching price sheet...' : `Use current price sheet (${data.price_sheet.current.name})`}</button>}
              {repPage && data.signature_status === 'signed' && data.work_order_available && <button type="button" className="cm-secondary-btn" disabled={workOrderBusy} onClick={() => void openWorkOrder()}>Work order</button>}
              {data.spark && data.spark.status !== 'completed' && <p role="status">{data.spark.status === 'running' ? 'Analyzing your inventory...' : data.spark.status === 'failed' ? 'Inventory report failed.' : 'Inventory report queued.'}</p>}
              {pdfError && <p ref={pdfMessage} className="cm-field-error" role="alert">{pdfError}</p>}
              {data.estimate?.charges && data.estimate.charges.length > 0 && (
                <div className="cm-estimate-breakdown">
                  <div className="cm-estimate-toolbar">
                    <div className="cm-estimate-breakdown-title">Price breakdown</div>
                  </div>
                  <div className="cm-estimate-charges-grid">
                    {(() => {
                      // The transportation package: right after its lines, their subtotal, where the rep sets one discount
                      // that is saved on each line. Customers see the subtotal when the lines have a discount.
                      const packageNames = ['Transportation charge', 'Fuel surcharge', 'Origin destination & administration Fee'];
                      const rows = groupedCharges();
                      const lastPackage = rows.reduce((last, charge, index) => packageNames.includes(charge.name) ? index : last, -1);
                      const packageRows = rows.filter(charge => packageNames.includes(charge.name));
                      const packageAfter = packageRows.reduce((sum, charge) => sum + charge.total, 0);
                      const packageBefore = packageRows.reduce((sum, charge) => sum + ((charge.discount_amount || 0) > 0 ? charge.subtotal || 0 : charge.total), 0);
                      const packageDiscount = Math.round((packageBefore - packageAfter) * 100) / 100;
                      // The discount's name, from the note it adds to its lines (" | Name: -$12.34").
                      const packageDiscountName = packageRows.filter(charge => (charge.discount_amount || 0) > 0)
                        .map(charge => charge.description.match(/ \| ([^|]*): -\$[\d,]+\.\d{2}( \(new rate [^)]*\))?$/)?.[1]?.trim())
                        .find(Boolean) || 'Discount';
                      return rows.map((charge, idx) => {
                      const target = charge.target;
                      // The package lines show their price before the discount, without its note; the discount is shown
                      // and set once, on their subtotal.
                      const inPackage = packageNames.includes(charge.name);
                      const discounted = !charge.children && (charge.discount_amount || 0) > 0;
                      // The rep's discount on this tab (saved with the amount it takes off).
                      const tabDiscount = charge.tab ? data.tab_discounts?.[charge.tab] : undefined;
                      const description = inPackage ? charge.description.replace(/ \| [^|]*: -\$[\d,]+\.\d{2}( \(new rate [^)]*\))?$/, '') : charge.description;
                      const choices = !repPage ? data.discount_choices : null;
                      const subtotal = idx === lastPackage && (repPage || packageDiscount > 0 || choices) ? <div className="cm-estimate-charge-row cm-package-subtotal">
                        <div><strong>Subtotal</strong>{packageDiscount > 0 && <small>{packageDiscountName}: -{money(packageDiscount)} ({Math.round(packageDiscount / packageBefore * 1000) / 10}%)</small>}
                          {choices && <label className="cm-discount-choice">Discount
                            <select value={choices.selected || ''} disabled={discountSaving || readOnly} onChange={event => void chooseDiscount(event.target.value || null)}>
                              <option value="">None</option>
                              {choices.options.map(option => <option key={option.title} value={option.title}>
                                {`${option.title} (${option.type === 'percent' ? `${option.value}% off` : option.type === 'amount' ? `${money(option.value)} off` : `${money(option.value)} per cu ft`})`}
                              </option>)}
                            </select>
                          </label>}
                          {discountError && <small className="cm-field-error" role="alert">{discountError}</small>}
                        </div>
                        <div className="cm-line-price">
                          {packageDiscount > 0 && <del>{money(packageBefore)}</del>}
                          <strong>{money(packageAfter)}</strong>
                          {repPage && <RepDiscounts base={base} headers={headers} onSaved={applyDiscount} chargeId="package" chargeName="Subtotal" />}
                        </div>
                      </div> : null;
                      return (<Fragment key={idx}>
                      <div className="cm-estimate-charge-row">
                        <div>
                          <strong>{charge.name}{target && <button type="button" className="cm-charge-edit" aria-label={`Edit ${charge.name}`} title={`Edit ${charge.name}`} onClick={() => openChargeQuestion(target)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="m16 3 5 5L8 21H3v-5L16 3Z M13 6l5 5"/></svg></button>}</strong>
                          {description && <small>{description}</small>}
                          {tabDiscount && tabDiscount.amount > 0 && <small>{tabDiscount.title}: -{money(tabDiscount.amount)}</small>}
                          {charge.children?.map((child, index) => <div key={index}>
                            {child.heading && <strong className="cm-charge-subheading">{child.heading}</strong>}
                            <div className="cm-stop-charge-detail" style={{paddingLeft: 12}}>
                            <div>
                              <span>{child.displayName || child.name}</span>
                              {child.description && <small>{child.description}</small>}
                            </div>
                            <div className="cm-line-price">
                              {(child.discount_amount || 0) > 0 && <del>{money(child.subtotal || 0)}</del>}
                              <strong>{child.pending ? 'Pending' : money(child.total)}</strong>
                              {repPage && child.id && !child.pending && <RepDiscounts base={base} headers={headers} onSaved={applyDiscount} chargeId={child.id} chargeName={child.displayName || child.name} />}
                            </div>
                            </div>
                          </div>)}
                        </div>
                        <div className="cm-line-price">
                          {discounted && !inPackage && <del>{money(charge.subtotal || 0)}</del>}
                          {tabDiscount && tabDiscount.amount > 0 && <del>{money(charge.total)}</del>}
                          {charge.pending && !charge.children ? 'Pending' : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(discounted && inPackage ? charge.subtotal || 0 : charge.total - (tabDiscount?.amount || 0))}{charge.children && charge.pending && <small> + pending</small>}
                          {repPage && charge.id && !charge.children && !charge.pending && !inPackage && <RepDiscounts base={base} headers={headers} onSaved={applyDiscount} chargeId={charge.id} chargeName={charge.name} />}
                          {repPage && charge.tab && <SectionDiscount base={base} headers={headers} onSaved={applyDiscount} tab={charge.tab} tabName={charge.name} current={tabDiscount} />}
                        </div>
                      </div>
                      {subtotal}
                    </Fragment>);});
                    })()}
                  </div>
                </div>
              )}

              {!!data.payments?.length && <section className="cm-payments" aria-label="Payments">
                <div className="cm-payments-header">
                  <strong>Payments</strong>
                  <button type="button" className="cm-secondary-btn" disabled={invoiceBusy} onClick={() => void openInvoice()}>{invoiceBusy ? 'Preparing invoice...' : 'View invoice'}</button>
                </div>
                {data.estimate && <div className="cm-payments-total cm-payments-balance"><span>Total</span><strong>{money(Number(data.estimate.price || 0))}</strong></div>}
                <ul>
                  {data.payments.map(payment => <li key={payment.id}>
                    <div>
                      <span>{payment.paid_at ? new Date(payment.paid_at + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : 'Date not set'}{payment.method ? ` \u00b7 ${payment.method}` : ''}</span>
                      {payment.confirmation_number && <small>Confirmation number: {payment.confirmation_number}</small>}
                    </div>
                    <strong>{money(payment.amount)}</strong>
                  </li>)}
                </ul>
                <div className="cm-payments-total"><span>Total paid</span><strong>{money(data.payments.reduce((sum, payment) => sum + payment.amount, 0))}</strong></div>
                {data.estimate && <div className="cm-payments-total cm-payments-balance"><span>Balance due</span><strong>{money(Number(data.estimate.price || 0) - data.payments.reduce((sum, payment) => sum + payment.amount, 0))}</strong></div>}
              </section>}

              {!estimateViewerOpen && pageSections.every(section => sections[section].ready) && <Signing key={accessId} base={base} headers={headers} customerName={data.name || ''} version="" onClose={() => {}} reportIds={(data.report_history || []).map(report => report.id)}
                disabled={!data.estimate || data.spark?.status !== 'completed' || pdfBusy || answersSaving || calculatingPrice || busy || pricingLoading || !!pricingLoadError} />}
              {estimateViewerOpen && <EstimateViewer key={estimateOpening} signedElsewhere={estimateSignedElsewhere} signatureRemovedElsewhere={estimateSignatureRemovedElsewhere} filename={pdfName('Estimate')} onSignatureRemoved={openCurrentEstimate} onSigned={signature => { viewerSigned.current = true; showSignature(signature); }} alreadySigned={preparedSigned} approved={preparedApproved} rep={repPage} fullDay={estimateFullDay} onApproved={() => setPreparedApproved(true)} base={base} headers={headers} customerName={data.name || ''} version={preparedEstimate} url={estimatePdfUrl} error={pdfError} onClose={() => setEstimateViewerOpen(false)} />}
              {data.estimate_needs_update && !!inventorySummary?.items && !priceProblem && <p role="status">Your inventory has changed. The displayed price needs to be recalculated. Open the estimate to update it before signing.</p>}
              <ReportHistory signatureStatus={data.signature_status} requiresResign={data.signature_status === 'changed'} reports={data.report_history || []} onSelect={selectReport} disabled={busy || calculatingPrice || answersSaving || reportState === 'running' || readOnly} fetchSignedPdf={fetchSignedPdf} fetchBillOfLadingPdf={fetchBillOfLadingPdf} />
              {!showQuestions && answersSaving && <p role="status">Saving your answers in the background...</p>}
              {!showQuestions && (packingError || termsError) && <p role="alert">{packingError || termsError} <button type="button" className="cm-secondary-btn" onClick={() => setShowQuestions(true)}>Review answers</button></p>}
            </div>}

            {<ManualInventoryModal onTotals={setInventorySummary} readOnly={readOnly} visible={showInventoryList} reload={inventoryReload} key={`${accessId}:${data.spark?.id || 'draft'}:${inventoryVersion}`} loadInventory={() => call('/inventory/editor')} packing={data.packing_package ? { full: data.packing_package.selection.mode === 'full' } : undefined} itemPacking={readOnly ? undefined : itemPacking} imageEndpoint={`${base}/question-images`} linkKey={key} session={session} draftKey={`cm_inventory_${accessId}_${data.spark?.id||'draft'}`} searchCatalog={(text, ids = []) => call('/inventory-catalog/search?' + new URLSearchParams([['q', text], ...ids.map(id => ['ids', id])]).toString())} downloadPdf={async body => {
              const response = await fetch(base + '/inventory.pdf', {
                method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' },
                body: JSON.stringify(body), cache: 'no-store',
              });
              if (!response.ok) {
                const result = await response.json().catch(() => ({}));
                throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not load inventory. Please try again.');
              }
              const url = URL.createObjectURL(await response.blob());
              const clientName = (data.name || '').replace(/[<>:"/\\|?*\u0000-\u001f\u007f]/g, '').trim().replace(/\.+$/, '');
              const companyName = (data.company_details?.name || data.company || '').replace(/[<>:"/\\|?*\u0000-\u001f\u007f]/g, '').trim().replace(/\.+$/, '');
              const serverFilename = response.headers.get('Content-Disposition')?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
              setInventoryPdf({ url, filename: serverFilename ? decodeURIComponent(serverFilename) : [companyName, 'Inventory', clientName].filter(Boolean).join(' - ') + '.pdf' });
            }} submitActions={async (requestId, edits, revision, reportId) => {
              const result = await call('/inventory/actions', {request_id:requestId, revision, report_id:reportId, ...edits}, 'PATCH');
              setCalculationError(''); setReportState('idle');
              // Saving the list does not reprice; the estimate is only marked as needing an update.
              // A signed estimate stays signed: only a note that changes were made.
              setData(previous => previous ? {...previous, estimate_needs_update: true,
                ...(previous.signature_status === 'signed' ? {signature_changed: true} : {})} : previous);
              return result;
            }} onDone={finishInventory} priced={!!data.estimate} onClose={changed => {
              setShowInventoryList(false);
              if (changed) void loadSection('inventory', true);
            }} />}
            {inventoryPdf && <InventoryViewer url={inventoryPdf.url} filename={inventoryPdf.filename} title={inventoryPdf.title} description={inventoryPdf.description} onClose={() => { URL.revokeObjectURL(inventoryPdf.url); setInventoryPdf(null); }} />}
            {showQuestions && (
              <div className="cm-modal-overlay" role="dialog" aria-modal="true" aria-labelledby="packing-title" onClick={event => { if (event.target === event.currentTarget) setShowQuestions(false); }}>
                <div className="cm-modal-card">
                  <div className="cm-question-heading">
                  <div className="cm-modal-header">
                    <div>
                      <span className="cm-eyebrow">{packingStep === 'items' ? 'MOVING TERMS' : 'ADDITIONAL SERVICES'}</span>
                      <h3 id="packing-title">{packingStep === 'stops' ? 'Additional stops' : packingStep === 'elevator' ? 'Elevator access' : packingStep === 'access' ? 'Truck access' : packingStep === 'stairs' ? 'Stairs' : packingStep === 'storage' ? 'Delivery availability & storage' : packingStep === 'items' ? 'A few details about your move' : packingStep === 'bulky' ? 'Packing & crating for your bulky items' : packingSection === 'boxes' ? 'Box packing' : packingSection === 'protection' ? 'Protecting your items' : 'Packing services'}</h3>
                      <p>{packingStep === 'stops' ? 'Add any other pickup or delivery addresses the movers need to visit.' : packingStep === 'elevator' ? 'Tell us whether the movers will use an elevator at either address.' : packingStep === 'access' ? 'Tell us how closely the truck can access both addresses.' : packingStep === 'stairs' ? 'Outdoor and shared-building stairs at pickup and delivery.' : packingStep === 'storage' ? 'Choose when you can begin receiving your shipment.' : packingStep === 'items' ? `Question ${currentTermsStep + 1} of ${termsGroups.length}` : packingStep === 'bulky' ? 'Choose who will pack or crate each item.' : packingSection === 'boxes' ? 'Choose who will pack each box type in your inventory.' : packingSection === 'protection' ? 'Fragile items must be boxed, and fabric items must be wrapped in plastic. Moving blankets are free.' : 'Choose packing services for your move.'}</p>
                    </div>
                    <button type="button" className="cm-modal-close" aria-label="Close" onClick={() => setShowQuestions(false)}>&times;</button>
                  </div>
                    <nav className="cm-question-tabs" aria-label="Questions">
                      {pricingSteps.flatMap<{id:string; step:PricingStep; index:number; label:string}>(step => step === 'items'
                        ? termsGroups.map((group, index) => ({id:`items:${index}`, step, index, label:group[0]?.question || `Moving terms ${index+1}`}))
                        : [{id:step, step, index:0, label:nextPricingLabels[step]}]
                      ).map((entry, index) => { const required=entry.step === 'items' ? missingQuestionTabs.has(entry.id) : stepNeedsAnswer(entry.step); return <button type="button" key={entry.id} className={required ? 'cm-question-required' : undefined} title={entry.label.charAt(0).toUpperCase() + entry.label.slice(1) + (required ? ' - Answer required' : '')} aria-current={packingStep === entry.step && (entry.step !== 'items' || currentTermsStep === entry.index) ? 'step' : undefined} onClick={() => {
                        setPackingStep(entry.step);
                        if(entry.step==='package')setPackingSection('service');
                        if (entry.step === 'items') changeTermsStep(entry.index);
                        setPackingError(''); setStopsMissing(false); setCarryMissing(false); setStairsMissing(false); setShuttleMissing(false); setElevatorMissing(false); setStorageMissing(false);
                        termsBody.current?.scrollTo({top:0});
                      }}><span className="cm-question-menu-number" aria-hidden="true">{index + 1}</span><span className="cm-question-menu-label">{entry.label.charAt(0).toUpperCase() + entry.label.slice(1)}</span>{required && <span className="cm-question-required-mark" role="img" aria-label="Answer required">!</span>}</button>})}
                    </nav>
                  </div>
                  {packingStep==='package'&&<nav className="cm-packing-subtabs cm-packing-subtabs-heading" aria-label="Packing services sections">{packingSections.map(section=><button type="button" key={section} aria-current={packingSection===section?'page':undefined} onClick={()=>{setPackingSection(section);setPackingError('');termsBody.current?.scrollTo({top:0});}}>{section==='service'?'Service':section==='boxes'?'Boxes':'Item protection'}</button>)}</nav>}
                  <div className="cm-modal-body" ref={termsBody} onChangeCapture={event=>{const action=(event.target as HTMLElement).closest<HTMLElement>('[data-customer-action]');if(action)lastCustomerAction.current=action.dataset.customerAction||null;}} onClickCapture={event=>{const action=(event.target as HTMLElement).closest<HTMLElement>('[data-customer-action]');if(action)lastCustomerAction.current=action.dataset.customerAction||null;}}>
                    <fieldset className="cm-read-only" disabled={readOnly}>
                    {packingStep === 'stops' && data.extra_stops ? <div style={{display:'grid',gap:24}}>{data.extra_stops.locations.map(group=><CustomerExtraStopsQuestion key={group.location} group={group} apiKey={data.google_maps_browser_key || ''} missing={stopsMissing && (stopsIncomplete[group.location] || group.answer==null || (group.answer && !group.stops.length))} onIncomplete={value=>{setStopsIncomplete(old=>({...old,[group.location]:value}));setStopsMissing(false);}} onChange={(has_stops,stop_change)=>savePricingChange({kind:'extra_stops',location:group.location,has_stops,stop_change})}/>)}</div> : packingStep === 'elevator' && data.elevator ? <div style={{display:'grid',gap:24}}>{data.elevator.locations.map(location=><CustomerElevatorQuestion key={location.location} config={data.elevator!} location={location} value={elevatorAnswers[location.location] ?? null} missing={elevatorMissing && elevatorAnswers[location.location] == null} onChange={elevator => { setElevatorAnswers(prev => ({ ...prev, [location.location]: elevator })); setElevatorMissing(false); savePricingChange({kind:'elevator',location:location.location,revision:location.revision,elevator: typeof elevator === 'boolean' ? elevator : undefined, access_unknown: elevator === 'unknown'}); }} />)}</div> : packingStep === 'access' ? <div style={{display:'grid',gap:24}}>
                      {pickupCarry && data.long_carry && <CustomerLongCarryQuestion key={`pickup:${pickupCarry.revision}`} config={data.long_carry} location={pickupCarry} value={carryAnswers.pickup ?? null} missing={carryMissing && carryAnswers.pickup == null} onChange={carry_feet => { setCarryAnswers(prev => ({...prev,pickup:carry_feet})); setCarryMissing(false); if (carry_feet !== null) savePricingChange({kind:'long_carry',location:'pickup',revision:pickupCarry.revision,...(carry_feet === 'unknown' ? {carry_unknown:true,carry_acknowledged:true} : {carry_feet})}); }} />}
                      {data.shuttle ? <fieldset data-customer-action="delivery-shuttle" style={{ border: shuttleMissing ? '1px solid #d32f2f' : '1px solid #e5d8d5', borderRadius: 12, padding: 18 }} aria-invalid={shuttleMissing}>
                      <legend>Delivery shuttle</legend>
                      {data.shuttle.automatic ? <p>A smaller shuttle vehicle is required for your delivery area and is included in your estimate.</p> : <>
                        <p><strong>{data.shuttle.question}</strong></p>
                        <p>If not, a smaller truck will bring your belongings to your address. Tell us below how close it can park to your entrance.</p>
                        <div className="cm-checklist">{([true, false, 'unknown'] as const).map(answer => <label className="cm-check-item" key={String(answer)}>
                          <input type="radio" name="shuttle-access" checked={shuttleAnswer === answer} onChange={() => { setShuttleAnswer(answer); setCarryAnswers(prev => ({...prev, delivery:null})); setShuttleMissing(false); savePricingChange(answer === 'unknown' ? { kind: 'shuttle', access_unknown: true, revision: data.shuttle!.revision } : { kind: 'shuttle', enabled: answer, revision: data.shuttle!.revision }); }} />
                          <span>{answer === 'unknown' ? "I don't know" : answer ? 'Yes, a semi-trailer can access the delivery address' : 'No, a shuttle is needed'}</span>
                        </label>)}</div>
                        {shuttleMissing && <p className="cm-field-error" role="alert">Please choose an answer.</p>}
                      </>}
                      <p>Shuttle rate: {money(data.shuttle.rate)} / cu ft for {data.shuttle.cubic_feet} billable cu ft</p>
                      {data.shuttle.minimum_cubic_feet > data.shuttle.inventory_cubic_feet && <p>Minimum billable: {data.shuttle.minimum_cubic_feet} cu ft</p>}
                      <p><strong>{data.shuttle.automatic || shuttleAnswer === false ? 'Shuttle charge' : 'Shuttle charge if needed'}: {money(shuttleAnswer === true && !data.shuttle.automatic ? 0 : data.shuttle.total)}</strong></p>
                      {showDeliveryCarry && deliveryCarry && data.long_carry && <div style={{borderTop:'1px solid #e5d8d5', marginTop:20, paddingTop:20}}>
                        <CustomerLongCarryQuestion key={`delivery:${deliveryCarry.revision}`} config={data.long_carry} shuttleCharge={data.shuttle.total} location={deliveryCarry} value={carryAnswers.delivery ?? null} missing={carryMissing} onChange={carry_feet => {
                          setCarryAnswers(prev => ({...prev, delivery:carry_feet})); setCarryMissing(false);
                          if (carry_feet !== null) savePricingChange({kind:'long_carry',location:'delivery',revision:deliveryCarry.revision,...(carry_feet === 'unknown' ? {carry_unknown:true,carry_acknowledged:true} : {carry_feet})});
                        }} />
                      </div>}
                      </fieldset> : deliveryCarry && data.long_carry ? <CustomerLongCarryQuestion key={`delivery:${deliveryCarry.revision}`} config={data.long_carry} location={deliveryCarry} value={carryAnswers.delivery ?? null} missing={carryMissing && carryAnswers.delivery == null} onChange={carry_feet => { setCarryAnswers(prev => ({...prev,delivery:carry_feet})); setCarryMissing(false); if (carry_feet !== null) savePricingChange({kind:'long_carry',location:'delivery',revision:deliveryCarry.revision,...(carry_feet === 'unknown' ? {carry_unknown:true,carry_acknowledged:true} : {carry_feet})}); }} /> : null}
                    </div> : packingStep === 'stairs' && data.stairs ? <div style={{display:'grid',gap:24}}>{data.stairs.locations.map(location=><CustomerStairsQuestion key={location.location} config={data.stairs!} location={location} value={stairsAnswers[location.location] ?? null} missing={stairsMissing && stairsAnswers[location.location] == null} onChange={flights => { setStairsAnswers(prev => ({ ...prev, [location.location]: flights })); setStairsMissing(false); if (flights !== null) savePricingChange({ kind: 'stairs', location: location.location, revision: location.revision, flights: typeof flights === 'number' ? flights : undefined, access_unknown: flights === 'unknown' }); }} />)}</div> : packingStep === 'storage' && data.storage ? <CustomerStorageQuestion saving={answersSaving} onPickupChange={saveStoragePickup} pickupEnd={data.pickup_window_end || ''} onPickupEndChange={saveStoragePickupEnd} config={data.storage} value={storageDate} missing={storageMissing} onChange={date => { setStorageDate(date); setStorageMissing(false); savePricingChange({ kind: 'storage', available_date: date }); }} /> : packingStep === 'items' ? <CustomerItemQuestions visibleIds={visibleTermsIds} validationAttempt={termsValidationAttempt} questions={data.item_questions || []} endpoint={base} linkKey={key} session={session} onSave={answer => {
                      const reportId = data.spark?.id;
                      answerPending.current += 1;
                      answerRevision.current += 1;
                      setAnswersSaving(true);
                      setAnswerSaveStarted(true);
                      // Keep navigation based on the latest choice, not the network response.
                      setData(current=>current?{...current,item_questions:current.item_questions?.map(question=>question.id===answer.question_id?{...question,saved:{answer_id:answer.answer_id,acknowledged:answer.acknowledged,pending:answer.pending,selected_items:answer.selected_items}}:question)}:current);
                      const task = answerQueue.current.then(async () => {
                        try {
                          applyPricingDelta(await call('/item-answer?compact=true', { ...answer, report_id: reportId }));
                          failedAnswers.current.delete(answer.question_id); setTermsError('');
                        }
                        catch (error) { failedAnswers.current.add(answer.question_id); setTermsError('Please retry the answer that could not be saved.'); throw error; }
                        finally { answerPending.current -= 1; if (!answerPending.current) setAnswersSaving(false); }
                      });
                      answerQueue.current = task.catch(() => {});
                      return task;
                    }} /> : packingStep === 'bulky' ? <>
                    <div className="cm-bulky-list">
                      {data.packing_items.map(item => (
                        <div className="cm-bulky-item" key={item.id} data-customer-action={`bulky:${item.id}`}>
                          <div className="cm-bulky-item-heading">
                            <QuestionReferenceImages compact name={item.name} endpoint={`${base}/question-images`} linkKey={key} session={session} />
                            <strong>{item.label}</strong>
                          </div>
                          <fieldset className="cm-bulky-services">
                            <legend className="cm-visually-hidden">Packing choice for {item.label}</legend>
                            <div className="cm-bulky-service-options">
                              <label>
                                <input type="radio" name={`service-${item.id}`} checked={!(item.id in packingSelection)} onChange={() => {
                                  setPackingSelection(prev => { const next = { ...prev }; delete next[item.id]; return next; });
                                  savePricingChange({ kind: 'bulky', item_id: item.id, service: null });
                                }} />
                                <span>Pack myself</span><strong>{money(0)}</strong>
                              </label>
                              {item.services.map(service => (
                                <label key={service.kind}>
                                  <input type="radio" name={`service-${item.id}`} checked={packingSelection[item.id] === service.kind} onChange={() => { setPackingSelection(prev => ({ ...prev, [item.id]: service.kind })); savePricingChange({ kind: 'bulky', item_id: item.id, service: service.kind }); }} />
                                  <span>{service.kind === 'packing' ? 'Packing' : 'Crating'}</span><strong>{money(service.price)}</strong>
                                </label>
                              ))}
                            </div>
                          </fieldset>
                        </div>
                      ))}
                    </div>
                    <div className="cm-bulky-total"><span>Selected services</span><strong>{money(data.packing_items.reduce((sum, item) => sum + (item.services.find(service => service.kind === packingSelection[item.id])?.price || 0), 0))}</strong></div>
                    </> : data.packing_package && <CustomerPackingOptions stage={packingSection} config={data.packing_package} selection={packageSelection} onChange={changePackage} disabled={false} />}
                    {!data.estimate && <p>Your choices will be saved and included when your estimate is ready.</p>}
                    {packingError && <div className="cm-save-error" role="alert"><p>{packingError}</p>{failedPricing.current.size > 0 && <button type="button" className="cm-secondary-btn" disabled={answersSaving} onClick={() => { for (const change of failedPricing.current.values()) savePricingChange(change); }}>{answersSaving ? 'Retrying...' : 'Try again'}</button>}</div>}
                    </fieldset>
                  </div>
                  {packingStep === 'items' && termsError && <p role="alert" className="cm-field-error">{termsError}</p>}
                  <div className="cm-modal-footer">
                    <button type="button" className="cm-secondary-btn" onClick={previousPricingStep}>{pricingSteps.indexOf(packingStep) === 0 && !(packingStep === 'items' && currentTermsStep > 0) ? 'Close' : 'Back'}</button>
                    {packingStep === 'items' ? <button type="button" className="slds-button cm-primary" aria-busy={answersSaving} onClick={nextTermsStep}>{currentTermsStep < termsGroups.length - 1 ? 'Next' : 'Done'}</button> : <button type="button" className="slds-button cm-primary" onClick={()=>void nextPricingStep()}>{packingStep==='package'&&nextPackingSection?`Next: ${nextPackingSection==='boxes'?'boxes':'item protection'}`:nextPricing ? `Next: ${nextPricingLabels[nextPricing]}` : 'Done'}</button>}

                  </div>
                  {<small className="cm-answer-autosave-note" role="status" aria-live="polite">{readOnly ? '' : answersSaving ? 'Saving...' : failedAnswers.current.size ? 'Could not save all answers. Please retry.' : answerSaveStarted ? <><span className="cm-save-check" aria-hidden="true">&#10003;</span> Saved</> : 'Your answers save automatically.'}</small>}
                </div>
              </div>
            )}
            {confirmRebuild && (
              <div className="cm-modal-overlay" role="dialog" aria-modal="true" aria-labelledby="cm-rebuild-title" onClick={event => { if (event.target === event.currentTarget) setConfirmRebuild(false); }} onKeyDown={event => { if (event.key === 'Escape') setConfirmRebuild(false); }}>
                <div className="cm-modal-card cm-confirm-card">
                  <div className="cm-modal-header">
                    <div>
                      <h3 id="cm-rebuild-title">Create your inventory again?</h3>
                      <p>This will create your inventory again from your media files. It takes up to 15 minutes, and it can't be stopped once it starts.</p>
                    </div>
                  </div>
                  <div className="cm-modal-footer">
                    <button type="button" className="cm-secondary-btn" autoFocus onClick={() => setConfirmRebuild(false)}>Cancel</button>
                    <button type="button" className="slds-button cm-primary" onClick={() => { setConfirmRebuild(false); void startReport(); }}>Yes, continue</button>
                  </div>
                </div>
              </div>
            )}
            <footer className="cm-footer">Your move. Your pace. We're here to help.</footer>

          </>
        )}
      </div>
    </div>
  );
}

function meetingTime(meeting:NonNullable<Details['walkthrough']>){
  if(meeting.scheduled_at)return new Date(meeting.scheduled_at).toLocaleString(undefined,{weekday:'long',month:'long',day:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'});
  const dates=meeting.availability.match(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z/g)||[];
  if(dates[0])return `${new Date(dates[0]).toLocaleString(undefined,{month:'long',day:'numeric',hour:'numeric',minute:'2-digit'})}${dates[1]?' - '+new Date(dates[1]).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit',timeZoneName:'short'}):''}`;
  return meeting.availability.split(';')[0];
}
