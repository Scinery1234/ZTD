import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import './App.css';
import { AuthProvider, useAuth } from './context/AuthContext';
import { isNative, syncReminders } from './native';
import { api } from './api';
import { asArray } from './utils/arrays';
import useCalendarAutoSync from './hooks/useCalendarAutoSync';
import TaskList from './components/TaskList';
import TaskForm from './components/TaskForm';
import TaskFilters from './components/TaskFilters';
import Header from './components/Header';
import Stats from './components/Stats';
import HatBar from './components/HatBar';
import CategorySection from './components/CategorySection';
import TimeboxView from './components/TimeboxView';
import PomodoroTimer from './components/PomodoroTimer';
import AnalyticsView from './components/AnalyticsView';
import TodayWins from './components/TodayWins';
import LoginPage from './pages/LoginPage';
import RegisterPage from './pages/RegisterPage';
import PricingPage from './pages/PricingPage';
import ResetPasswordPage from './pages/ResetPasswordPage';
import VerifyEmailPage from './pages/VerifyEmailPage';
import VerifyBanner from './components/VerifyBanner';
import CalendarSync from './components/CalendarSync';
import GoalsStrip from './components/GoalsStrip';
import LooseThreads from './components/LooseThreads';
import AIHub from './components/AIHub';
import UndoToast from './components/UndoToast';
import { useUndoDelete } from './hooks/useUndoDelete';
import AppFooter from './components/AppFooter';
import Onboarding from './components/Onboarding';
import AccountPage from './pages/AccountPage';
import CoachApp from './pages/CoachApp';
import PlanPage from './pages/PlanYourYear';
import { startRoutine } from './routines';
import GuestStart from './components/GuestStart';
import { parseTasks, toServerInput } from './utils/naturalTask';
import { addLooseThread } from './utils/looseThreads';
import { GUEST_DONE_KEY, GUEST_TASKS_KEY, loadGuest, moveGuestTasks, saveGuest } from './utils/guestTasks';
import { getPlanChoice, setPlanChoice, readPlanFromHash } from './utils/planChoice';
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';

// ---- Offline cache ----
// Last known task list, so the app opens with real content when the network is
// unavailable rather than an empty screen. Read-only: edits still need the API.
const TASK_CACHE_KEY = 'mh_tasks_cache';

function cacheTasks(tasks) {
  try { localStorage.setItem(TASK_CACHE_KEY, JSON.stringify(tasks || [])); }
  catch { /* quota or private mode — the cache is optional */ }
}

function loadCachedTasks() {
  try { return JSON.parse(localStorage.getItem(TASK_CACHE_KEY) || '[]'); }
  catch { return []; }
}

// ---- Guest Task App ----
function GuestTaskApp({ onSignUp, onLogin }) {
  const [allTasks, setTasks] = useState(() => loadGuest(GUEST_TASKS_KEY));
  const [doneTasks, setDoneTasks] = useState(() => loadGuest(GUEST_DONE_KEY));
  const [filter, setFilter] = useState('all');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [selectedPriority, setSelectedPriority] = useState('');
  const [viewMode, setViewMode] = useState('active');

  const persist = (newTasks, newDone) => {
    if (newTasks !== undefined) { setTasks(newTasks); saveGuest(GUEST_TASKS_KEY, newTasks); }
    if (newDone !== undefined) { setDoneTasks(newDone); saveGuest(GUEST_DONE_KEY, newDone); }
  };

  const { hidden, pending: justDeleted, remove, undo } = useUndoDelete((task) => {
    persist(allTasks.filter(t => t.id !== task.id), undefined);
  });
  const tasks = allTasks.filter(t => !hidden.includes(t.id));

  const addTask = (taskData) => {
    let parsed;
    if (taskData.input) {
      parsed = parseTasks(taskData.input);
    } else {
      parsed = [{ description: taskData.description || '', category: taskData.category || '', priority: taskData.priority || '', recurring: taskData.recurring || '', due: taskData.due || null }];
    }
    const id = Date.now();
    persist([...allTasks, ...parsed.map((t, i) => ({ id: id + i, ...t, position: allTasks.length + i }))], undefined);
  };

  const updateTask = (id, data) => {
    persist(allTasks.map(t => t.id === id ? { ...t, ...data } : t), undefined);
  };

  const deleteTask = (id) => {
    remove(tasks.find(t => t.id === id));
  };

  const markDone = (id) => {
    const task = tasks.find(t => t.id === id);
    if (!task) return;
    const doneTask = { ...task, completed_at: new Date().toISOString() };
    persist(allTasks.filter(t => t.id !== id), [...doneTasks, doneTask]);
  };

  // ---- Bulk actions (multi-select in the task list) ----
  const bulkMarkDone = (ids) => {
    const idSet = new Set(ids);
    const now = new Date().toISOString();
    const moving = tasks.filter(t => idSet.has(t.id)).map(t => ({ ...t, completed_at: now }));
    persist(allTasks.filter(t => !idSet.has(t.id)), [...doneTasks, ...moving]);
  };

  const bulkDelete = (ids) => {
    const idSet = new Set(ids);
    persist(allTasks.filter(t => !idSet.has(t.id)), undefined);
  };

  const bulkUpdate = (ids, data) => {
    const idSet = new Set(ids);
    persist(allTasks.map(t => (idSet.has(t.id) ? { ...t, ...data } : t)), undefined);
  };

  // The list may be filtered: keep the tasks it left out.
  const reorderTasks = (reordered) => {
    const moved = new Set(reordered.map(t => t.id));
    persist([...reordered, ...allTasks.filter(t => !moved.has(t.id))], undefined);
  };

  const getFilteredTasks = () => {
    let filtered = tasks;
    if (filter === 'category' && selectedCategory)
      filtered = filtered.filter(t => (t.category || 'Uncategorized') === selectedCategory);
    if (filter === 'priority' && selectedPriority)
      filtered = filtered.filter(t => (t.priority || '') === selectedPriority);
    return filtered;
  };

  const getCategories = () => [...new Set(tasks.map(t => t.category || 'Uncategorized'))].sort();

  return (
    <div className="app">
      <div className="guest-banner">
        <span>You're in guest mode - tasks will be lost when you close this tab.</span>
        <div className="guest-banner-actions">
          <button
            type="button"
            className="guest-banner-btn"
            onClick={() => onSignUp()}
          >
            Create free account
          </button>
          <button
            type="button"
            className="guest-banner-btn guest-banner-btn--outline"
            onClick={() => onLogin()}
          >
            Log in
          </button>
        </div>
      </div>
      <Header onShowPricing={null} guestMode />
      <div className={`app-body${viewMode === 'threads' ? ' app-body--threads' : ''}`}>
        <div className="container">
          <div className="view-controls">
            <button className={`view-btn ${viewMode === 'active' ? 'active' : ''}`} onClick={() => setViewMode('active')}>Active Tasks</button>
            <button className={`view-btn ${viewMode === 'done' ? 'active' : ''}`} onClick={() => setViewMode('done')}>Completed ({doneTasks.length})</button>
            <button className={`view-btn view-btn--mobile-only ${viewMode === 'threads' ? 'active' : ''}`} onClick={() => setViewMode('threads')}>Threads</button>
          </div>

          {viewMode === 'active' && (
            <>
              <GuestStart onAddTask={addTask} onSignUp={onSignUp} />
              <TaskForm onAdd={addTask} categories={getCategories()} autoFocus={false} />
              {tasks.length > 0 && <TaskList
                tasks={getFilteredTasks()}
                onUpdate={updateTask}
                onDelete={deleteTask}
                onMarkDone={markDone}
                onReorder={reorderTasks}
                viewMode="active"
                onBulkDone={bulkMarkDone}
                onBulkDelete={bulkDelete}
                onBulkUpdate={bulkUpdate}
              />}
              {tasks.length > 1 && <TaskFilters
                filter={filter}
                setFilter={setFilter}
                categories={getCategories()}
                selectedCategory={selectedCategory}
                setSelectedCategory={setSelectedCategory}
                selectedPriority={selectedPriority}
                setSelectedPriority={setSelectedPriority}
              />}
              {(tasks.length > 0 || doneTasks.length > 0) && <Stats tasks={tasks} doneTasks={doneTasks} />}
            </>
          )}

          {viewMode === 'done' && <TaskList tasks={doneTasks} viewMode="done" />}
        </div>
        <LooseThreads />
      </div>
      <AppFooter />
      <UndoToast task={justDeleted} onUndo={undo} />
    </div>
  );
}

// ---- Completed tasks collapsible section ----
function CompletedSection({ doneTasks, onUnmarkDone }) {
  const [open, setOpen] = useState(false);
  if (doneTasks.length === 0) return null;
  return (
    <div className="completed-section">
      <button className="completed-toggle" onClick={() => setOpen((o) => !o)}>
        <span className="completed-toggle-icon">{open ? '▾' : '▸'}</span>
        Completed
        <span className="completed-count">{doneTasks.length}</span>
      </button>
      {open && (
        <div className="completed-list">
          <TaskList tasks={doneTasks} viewMode="done" onUnmarkDone={onUnmarkDone} />
        </div>
      )}
    </div>
  );
}

// ---- Categories drag-drop view ----
const CategoriesView = ({ categories, tasks, onUpdate, onDelete, onMarkDone, onAddTask, onReorderCategories, hats, onBulkDone, onBulkDelete, onBulkUpdate }) => {
  const [items, setItems] = useState(categories);

  useEffect(() => { setItems(categories); }, [categories]);

  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
  );

  const handleDragEnd = (event) => {
    const { active, over } = event;
    if (over && active.id !== over.id) {
      const oldIndex = items.findIndex((i) => `category-${i}` === active.id);
      const newIndex = items.findIndex((i) => `category-${i}` === over.id);
      const newOrder = arrayMove(items, oldIndex, newIndex);
      setItems(newOrder);
      onReorderCategories(newOrder);
    }
  };

  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
      <SortableContext
        items={items.map((cat) => `category-${cat}`)}
        strategy={verticalListSortingStrategy}
      >
        <div className="categories-view">
          {items.map((category) => (
            <CategorySection
              key={category}
              category={category}
              tasks={tasks.filter((t) => (t.category || 'Uncategorized') === category)}
              onUpdate={onUpdate}
              onDelete={onDelete}
              onMarkDone={onMarkDone}
              onCategoryClick={(cat) => {
                const el = document.querySelector(`[data-category="${cat}"]`);
                if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
              }}
              onAddTask={(taskData) =>
                onAddTask({ ...taskData, input: taskData.input ? `${taskData.input} @${category}`.trim() : taskData.input, category })
              }
              hats={hats}
              onBulkDone={onBulkDone}
              onBulkDelete={onBulkDelete}
              onBulkUpdate={onBulkUpdate}
            />
          ))}
        </div>
      </SortableContext>
    </DndContext>
  );
};

// Tracks a min-width media query (collapsible columns are desktop-only).
function useMinWidth(px) {
  const [ok, setOk] = useState(() =>
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia(`(min-width: ${px}px)`).matches
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined;
    const mq = window.matchMedia(`(min-width: ${px}px)`);
    const onChange = (e) => setOk(e.matches);
    setOk(mq.matches);
    if (mq.addEventListener) mq.addEventListener('change', onChange);
    else mq.addListener(onChange);
    return () => {
      if (mq.removeEventListener) mq.removeEventListener('change', onChange);
      else mq.removeListener(onChange);
    };
  }, [px]);
  return ok;
}

// ---- Main authenticated app ----
function TaskApp() {
  const { user, subscription, refreshSubscription } = useAuth();
  const [allTasks, setTasks] = useState([]);
  const { hidden, pending: justDeleted, remove, undo, flush: flushDelete } = useUndoDelete(async (task, options) => {
    try {
      await api.deleteTask(task.id, options);
      setTasks((prev) => prev.filter((t) => t.id !== task.id));
      await refreshSubscription();
    } catch (err) {
      console.error('Error deleting task:', err);
      await fetchTasks();
    }
  });
  const tasks = useMemo(() => (hidden.length ? allTasks.filter((t) => !hidden.includes(t.id)) : allTasks), [allTasks, hidden]);
  const [doneTasks, setDoneTasks] = useState([]);
  const [hats, setHats] = useState([]);
  const [selectedHatIds, setSelectedHatIds] = useState(new Set()); // empty = All
  const [filter, setFilter] = useState('all');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [selectedPriority, setSelectedPriority] = useState('');
  const [viewMode, setViewMode] = useState('active');
  const [dataSyncing, setDataSyncing] = useState(true);
  const [categoryOrder, setCategoryOrder] = useState([]);
  // Someone who chose Pro or Premium before signing up goes to that plan first.
  const [chosenPlan] = useState(() => (isNative() ? null : getPlanChoice()));
  const [showPricing, setShowPricing] = useState(Boolean(chosenPlan));
  useEffect(() => { setPlanChoice(null); }, []);
  const [showAccount, setShowAccount] = useState(false);
  const [limitError, setLimitError] = useState('');
  const [threadSaved, setThreadSaved] = useState(false);
  // Apple requires digital purchases to go through StoreKit and rejects apps
  // that sell subscriptions through anything else, so the native build never
  // opens the pricing/checkout flow. Upgrades stay on the web.
  const nativeApp = isNative();
  const openPricing = useCallback(() => {
    if (!nativeApp) setShowPricing(true);
  }, [nativeApp]);
  const [pomodoroOpen, setPomodoroOpen] = useState(false);
  const [pomodoroTask, setPomodoroTask] = useState(null);
  const [showCalendarSync, setShowCalendarSync] = useState(false);
  const [calendarSyncNonce, setCalendarSyncNonce] = useState(0);   // bump → timebox re-reads calendars
  const [calendarConnected, setCalendarConnected] = useState(false);
  const [calendarConns, setCalendarConns] = useState([]);   // connections with their prefs
  const [tasksLoaded, setTasksLoaded] = useState(false);
  const [calendarConnectNotice, setCalendarConnectNotice] = useState(null);

  // Collapsible main column (desktop only — mobile stacks the panels)
  const isWideLayout = useMinWidth(901);
  const [mainCollapsed, setMainCollapsed] = useState(() => {
    try { return localStorage.getItem('mh_main_collapsed') === '1'; } catch { return false; }
  });
  const toggleMainCollapsed = (v) => {
    setMainCollapsed(v);
    try { localStorage.setItem('mh_main_collapsed', v ? '1' : '0'); } catch { /* ignore */ }
  };
  const mainIsCollapsed = mainCollapsed && isWideLayout;
  // "Back to tasks" in the AI hub.
  useEffect(() => {
    const show = () => { toggleMainCollapsed(false); setViewMode('active'); };
    window.addEventListener('mh-show-tasks', show);
    return () => window.removeEventListener('mh-show-tasks', show);
  }, []);

  const handlePomodoroComplete = useCallback(async (taskId) => {
    try {
      const { pomodoro_count } = await api.incrementPomodoro(taskId);
      setTasks(prev => prev.map(t => t.id === taskId ? { ...t, pomodoro_count } : t));
      setPomodoroTask(prev => prev?.id === taskId ? { ...prev, pomodoro_count } : prev);
    } catch (err) {
      console.error('Failed to record pomodoro:', err);
    }
  }, []);

  // Upgrade redirect
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('upgrade') === 'success') {
      refreshSubscription();
      window.history.replaceState({}, '', '/');
    }
  }, [refreshSubscription]);

  // Reminder emails link to ?routine=morning|evening: open that routine
  // once the coach has mounted.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const kind = params.get('routine');
    if (kind !== 'morning' && kind !== 'evening') return undefined;
    params.delete('routine');
    const qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : '') + window.location.hash);
    const timer = setTimeout(() => startRoutine(kind), 700);
    return () => clearTimeout(timer);
  }, []);

  // Links like /app?coach=clarity (e.g. from "Plan your year") open that coach.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const coach = params.get('coach');
    if (!coach || !/^[a-z]{2,20}$/.test(coach)) return undefined;
    params.delete('coach');
    const qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : '') + window.location.hash);
    const timer = setTimeout(() => window.dispatchEvent(
      new CustomEvent('mh-open-ai-hub', { detail: { coach } })), 700);
    return () => clearTimeout(timer);
  }, []);

  // Calendar OAuth return — detected via #calendar-connected hash
  useEffect(() => {
    const hash = window.location.hash || '';
    if (hash.startsWith('#calendar-connected')) {
      const qs = hash.split('?')[1] || '';
      const params = new URLSearchParams(qs);
      const provider = params.get('provider');
      const hasError = params.get('error') === '1';
      window.history.replaceState({}, '', window.location.pathname);
      if (!hasError && provider) {
        setCalendarConnectNotice(provider);
        setCalendarConnected(true);
        setTimeout(() => setCalendarConnectNotice(null), 5000);
      }
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Load calendar connection status (premium only)
  useEffect(() => {
    if (subscription?.tier === 'premium') {
      api.calendarConnections()
        .then(conns => { setCalendarConns(conns); setCalendarConnected(conns.length > 0); })
        .catch(() => {});
    }
  }, [subscription?.tier]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleSyncToCalendar = useCallback(async () => {
    if (!calendarConnected) {
      setShowCalendarSync(true);
      return;
    }
    try {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      const result = await api.calendarPush(timezone);
      if (result.tasks) {
        const map = {};
        result.tasks.forEach(t => { map[t.id] = t; });
        setTasks(prev => prev.map(t => map[t.id] ? { ...t, ...map[t.id] } : t));
      }
      setCalendarSyncNonce(n => n + 1);
      alert(`Synced ${result.pushed} task${result.pushed !== 1 ? 's' : ''} with your calendar.`);
    } catch (err) {
      if (err.data?.no_connection) {
        setShowCalendarSync(true);
      } else {
        alert(err.message || 'Sync failed');
      }
    }
  }, [calendarConnected]);

  const handleCalendarDeleteEvent = useCallback(async (taskId) => {
    try {
      const result = await api.calendarDeleteEvent(taskId);
      if (result.task) {
        setTasks(prev => prev.map(t => t.id === taskId ? { ...t, ...result.task } : t));
      }
    } catch (err) {
      console.error('Failed to remove calendar event:', err);
    }
  }, []);

  // Load category order from localStorage
  useEffect(() => {
    const saved = localStorage.getItem('mh_category_order');
    if (saved) try { setCategoryOrder(JSON.parse(saved)); } catch {}
  }, []);

  const fetchTasks = useCallback(async () => {
    try {
      const data = await api.getTasks();
      const list = asArray(data);
      setTasks(list);
      setTasksLoaded(true);
      cacheTasks(list);          // so the app still opens something offline
    } catch (err) {
      console.error('Error fetching tasks:', err);
      // On a phone in a tunnel, showing the last known list beats a blank app.
      const cached = loadCachedTasks();
      if (cached.length) setTasks(cached);
    }
  }, []);

  const fetchDoneTasks = useCallback(async () => {
    try {
      const data = await api.getDoneTasks();
      setDoneTasks(asArray(data));
    } catch (err) {
      console.error('Error fetching done tasks:', err);
    }
  }, []);

  const fetchHats = async () => {
    try {
      const data = await api.getHats();
      setHats(asArray(data));
    } catch (err) {
      console.error('Error fetching hats:', err);
    }
  };

  // Goals (goal-setting framework — max 3 active per hat)
  const [goals, setGoals] = useState([]);
  // Goals sit above the task box once there are some. Before that, the box and
  // the list come first, so a new person sees their first task arrive. Decided
  // once per visit, so making a goal doesn't move the panel under their finger.
  const [goalsOnTop, setGoalsOnTop] = useState(null);     // null = not loaded yet
  const fetchGoals = useCallback(async () => {
    try {
      const list = asArray(await api.getGoals());
      setGoals(list);
      setGoalsOnTop((was) => (was === null ? list.length > 0 : was));
    } catch (err) {
      console.error('Error fetching goals:', err);
      setGoalsOnTop((was) => (was === null ? true : was));
    }
  }, []);

  // Achieved + archived goals, loaded on demand when the user opens the shelf.
  const fetchPastGoals = useCallback(async () => {
    try {
      const all = asArray(await api.getGoals(true));
      return all.filter((g) => g.status && g.status !== 'active');
    } catch (err) {
      console.error('Error fetching past goals:', err);
      return [];
    }
  }, []);

  const restoreGoal = async (id) => {
    try { await api.updateGoal(id, { status: 'active' }); await fetchGoals(); }
    catch (err) { alert(err.message || 'Could not restore goal'); }
  };
  const deleteGoalForever = async (id) => {
    try { await api.deleteGoal(id); await fetchGoals(); }
    catch (err) { console.error('Goal delete failed:', err); }
  };

  const createGoal = async (data) => {
    await api.createGoal(data);   // limit errors bubble to the form
    await fetchGoals();
  };
  const checkinGoal = async (id, note) => {
    try { await api.checkinGoal(id, note); await fetchGoals(); }
    catch (err) { console.error('Goal check-in failed:', err); }
  };
  const achieveGoal = async (id) => {
    try { await api.updateGoal(id, { status: 'achieved' }); await fetchGoals(); }
    catch (err) { console.error('Goal achieve failed:', err); }
  };
  const archiveGoal = async (id) => {
    try { await api.updateGoal(id, { status: 'archived' }); await fetchGoals(); }
    catch (err) { console.error('Goal archive failed:', err); }
  };
  const toggleMilestone = async (goalId, m) => {
    try { await api.updateMilestone(goalId, m.id, { done: !m.done }); await fetchGoals(); }
    catch (err) { console.error('Milestone toggle failed:', err); }
  };
  const addMilestone = async (goalId, title) => {
    try { await api.addMilestone(goalId, title); await fetchGoals(); }
    catch (err) { alert(err.message || 'Could not add milestone'); }
  };
  const removeMilestone = async (goalId, milestoneId) => {
    try { await api.deleteMilestone(goalId, milestoneId); await fetchGoals(); }
    catch (err) { console.error('Milestone remove failed:', err); }
  };
  const renameGoal = async (goalId, title) => {
    try { await api.updateGoal(goalId, { title }); await fetchGoals(); }
    catch (err) { alert(err.message || 'Could not rename goal'); }
  };
  const renameMilestone = async (goalId, milestoneId, title) => {
    try { await api.updateMilestone(goalId, milestoneId, { title }); await fetchGoals(); }
    catch (err) { console.error('Milestone rename failed:', err); }
  };
  const setMilestoneDue = async (goalId, milestoneId, due) => {
    try { await api.updateMilestone(goalId, milestoneId, { due: due || '' }); await fetchGoals(); }
    catch (err) { console.error('Milestone due date failed:', err); }
  };
  const reorderMilestones = async (goalId, ids) => {
    try { await api.reorderMilestones(goalId, ids); await fetchGoals(); }
    catch (err) { console.error('Milestone reorder failed:', err); }
  };
  // Tasks created under a milestone land in the normal task list, tagged with
  // the goal's name — that tag is the visible link from a task back to its goal.
  const addLinkedTask = async (milestone, goal, description) => {
    await addTask({
      description: (description || milestone.title),
      milestone_id: milestone.id,
      category: (goal?.title || '').trim().slice(0, 100),
      ...(milestone.due ? { due: milestone.due } : {}),
    });
  };

  // Load in background — shell renders immediately; banner until first sync completes
  useEffect(() => {
    setDataSyncing(true);
    void Promise.all([fetchTasks(), fetchDoneTasks(), fetchHats(), fetchGoals()])
      .catch((e) => console.error('Bootstrap fetch failed:', e))
      .finally(() => setDataSyncing(false));
  }, [fetchTasks, fetchDoneTasks, fetchGoals]);

  // Tasks made in guest mode, in this tab, come along to the account.
  useEffect(() => {
    void moveGuestTasks({ add: api.addTask, keepAsThread: addLooseThread }).then(({ tasks: added, threads }) => {
      if (threads) setThreadSaved(true);
      if (added || threads) { void fetchTasks(); void refreshSubscription(); }
    });
  }, [user?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep on-device reminders in step with the task list. No-op on the web;
  // in the app the device fires these itself, so they work offline.
  useEffect(() => {
    if (!nativeApp) return;
    const t = setTimeout(() => { void syncReminders(tasks); }, 800);
    return () => clearTimeout(t);      // debounce bursts of edits
  }, [tasks, nativeApp]);

  const toggleHat = (hatId) => {
    if (hatId === null) {
      // "All" clicked — clear selection
      setSelectedHatIds(new Set());
      return;
    }
    setSelectedHatIds((prev) => {
      const next = new Set(prev);
      if (next.has(hatId)) {
        next.delete(hatId);
      } else {
        next.add(hatId);
      }
      return next;
    });
  };

  // The server keeps a deleted hat's tasks and goals, with no hat: match that.
  const hatDeleted = (hatId) => {
    const unfile = (list) => list.map((x) => (x.hat_id === hatId ? { ...x, hat_id: null } : x));
    setHats((prev) => prev.filter((h) => h.id !== hatId));
    setSelectedHatIds((prev) => new Set([...prev].filter((id) => id !== hatId)));
    setTasks(unfile);
    setDoneTasks(unfile);
    setGoals(unfile);
  };

  const addTask = async (taskData) => {
    const barHatId = selectedHatIds.size === 1 ? [...selectedHatIds][0] : null;
    const hat_id = (taskData.hat_id != null && taskData.hat_id !== '')
      ? Number(taskData.hat_id)
      : barHatId;
    try {
      setLimitError('');
      await flushDelete();             // so a full list has room for this one
      const fields = { ...taskData };
      if (fields.input) fields.input = toServerInput(fields.input);
      await api.addTask({ ...fields, hat_id });
      await fetchTasks();
      await refreshSubscription();
    } catch (err) {
      if (err.data?.upgrade_required) {
        setLimitError(err.message);
        openPricing();
      } else {
        alert(`Failed to add task: ${err.message}`);
      }
    }
  };

  // One task's saves go out one at a time, in the order they were made, and
  // only the reply to the latest is shown. Ticking two subtasks quickly sends
  // the whole list twice: out of order, the older list would win and undo a tick.
  const saves = useRef(new Map());     // task id -> { latest, last }
  const updateTask = useCallback(async (taskId, taskData) => {
    setTasks(prev => prev.map(t => t.id === taskId ? { ...t, ...taskData } : t));
    const queue = saves.current.get(taskId) || { latest: 0, last: Promise.resolve() };
    saves.current.set(taskId, queue);
    queue.latest += 1;
    const mine = queue.latest;
    const request = queue.last.then(() => api.updateTask(taskId, taskData));
    queue.last = request.catch(() => {});
    try {
      const updated = await request;
      // Apply server response so natural-language fields (e.g. due date) are stored in parsed form
      if (queue.latest === mine) setTasks(prev => prev.map(t => t.id === taskId ? { ...t, ...updated } : t));
    } catch (err) {
      console.error('Error updating task:', err);
      await fetchTasks();
    }
  }, [fetchTasks]);

  // Update task state locally without an HTTP round-trip (used by auto-schedule batch)
  const applyTaskUpdates = useCallback((updates) => {
    const map = {};
    updates.forEach(u => { map[u.id] = u; });
    setTasks(prev => prev.map(t => map[t.id] ? { ...t, ...map[t.id] } : t));
  }, []);

  // Automatic calendar sync, where a connected calendar has it switched on.
  const autoSyncs = (kind) => subscription?.tier === 'premium' && calendarConns.some(c =>
    c.prefs?.send_tasks && c.prefs?.auto_sync && (c.prefs?.auto_sync_on || []).includes(kind));
  const autoRemovesEvents = autoSyncs('remove');
  useCalendarAutoSync({
    tasks: allTasks,           // one that can still be undone keeps its event
    tasksLoaded,
    enabled: autoSyncs('add') || autoSyncs('change') || autoRemovesEvents,
    onTasksSynced: applyTaskUpdates,
  });

  const deleteTask = (taskId) => remove(tasks.find((t) => t.id === taskId));

  const markDone = async (taskId) => {
    const wasLinked = tasks.find(t => t.id === taskId)?.milestone_id != null;
    setTasks(prev => prev.filter(t => t.id !== taskId));
    try {
      await api.markDone(taskId);
      await fetchDoneTasks();
      if (wasLinked) await fetchGoals();   // milestone may have auto-completed
      await refreshSubscription();
    } catch (err) {
      console.error('Error marking task done:', err);
      await fetchTasks();
    }
  };

  const unmarkDone = async (doneTaskId) => {
    try {
      await api.unmarkDone(doneTaskId);
      await fetchTasks();
      await fetchDoneTasks();
      await refreshSubscription();
    } catch (err) {
      console.error('Error restoring task:', err);
    }
  };

  const reorderTasks = async (reorderedTasks) => {
    try {
      await api.reorder(reorderedTasks);
      // The list may be filtered (one hat, one category): keep the tasks it left out.
      const moved = new Set(reorderedTasks.map((t) => t.id));
      setTasks((prev) => [
        ...reorderedTasks.map((t, i) => ({ ...t, position: i })),
        ...prev.filter((t) => !moved.has(t.id)),
      ]);
    } catch (err) {
      console.error('Error reordering tasks:', err);
      fetchTasks();
    }
  };

  // ---- Bulk actions (multi-select in the task list) ----
  const bulkMarkDone = async (ids) => {
    const idSet = new Set(ids);
    setTasks((prev) => prev.filter((t) => !idSet.has(t.id)));
    try {
      for (const id of ids) await api.markDone(id);
    } catch (err) {
      console.error('Bulk mark-done failed:', err);
    } finally {
      await Promise.all([fetchTasks(), fetchDoneTasks(), fetchGoals()]);
      await refreshSubscription();
    }
  };

  const bulkDelete = async (ids) => {
    const idSet = new Set(ids);
    setTasks((prev) => prev.filter((t) => !idSet.has(t.id)));
    try {
      for (const id of ids) await api.deleteTask(id);
    } catch (err) {
      console.error('Bulk delete failed:', err);
    } finally {
      await fetchTasks();
      await refreshSubscription();
    }
  };

  const bulkUpdate = async (ids, data) => {
    const idSet = new Set(ids);
    setTasks((prev) => prev.map((t) => (idSet.has(t.id) ? { ...t, ...data } : t)));
    try {
      for (const id of ids) await api.updateTask(id, data);
    } catch (err) {
      console.error('Bulk update failed:', err);
    } finally {
      await fetchTasks();
    }
  };

  const getFilteredTasks = () => {
    let filtered = tasks;
    if (selectedHatIds.size > 0)
      filtered = filtered.filter((t) => selectedHatIds.has(t.hat_id));
    if (filter === 'category' && selectedCategory)
      filtered = filtered.filter((t) => (t.category || 'Uncategorized') === selectedCategory);
    if (filter === 'priority' && selectedPriority)
      filtered = filtered.filter((t) => (t.priority || '') === selectedPriority);
    return filtered;
  };

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const visibleTasks = React.useMemo(() =>
    selectedHatIds.size > 0 ? tasks.filter((t) => selectedHatIds.has(t.hat_id)) : tasks,
  [tasks, selectedHatIds]); // eslint-disable-line react-hooks/exhaustive-deps
  const getVisibleTasks = () => visibleTasks;

  const getCategories = () => {
    const all = [...new Set(getVisibleTasks().map((t) => t.category || 'Uncategorized'))];
    if (categoryOrder.length > 0) {
      const ordered = categoryOrder.filter((c) => all.includes(c));
      const unordered = all.filter((c) => !categoryOrder.includes(c)).sort();
      return [...ordered, ...unordered];
    }
    return all.sort();
  };

  const saveCategoryOrder = (newOrder) => {
    setCategoryOrder(newOrder);
    localStorage.setItem('mh_category_order', JSON.stringify(newOrder));
  };

  if (showPricing) return <PricingPage chosenPlan={chosenPlan} onBack={() => setShowPricing(false)} />;
  if (showAccount) {
    return (
      <AccountPage
        onBack={() => setShowAccount(false)}
        onShowPricing={nativeApp ? null : () => { setShowAccount(false); openPricing(); }}
      />
    );
  }

  const atLimit = subscription?.at_limit && !justDeleted;   // deleting one makes room
  // The free plan's task list is full: the idea is still kept, as a Loose Thread.
  const keepAsThread = ({ input, description }) => {
    if (addLooseThread(input || description)) setThreadSaved(true);
    else alert('Your browser wouldn’t save that. Copy it somewhere safe for now.');
  };

  const goalsStrip = (
    <GoalsStrip
      goals={goals}
      hats={hats}
      selectedHatIds={selectedHatIds}
      onCreate={createGoal}
      onCheckin={checkinGoal}
      onAchieve={achieveGoal}
      onArchive={archiveGoal}
      onToggleMilestone={toggleMilestone}
      onAddMilestone={addMilestone}
      onRemoveMilestone={removeMilestone}
      onRenameGoal={renameGoal}
      onRenameMilestone={renameMilestone}
      onMilestoneDue={setMilestoneDue}
      onReorderMilestones={reorderMilestones}
      onFetchPastGoals={fetchPastGoals}
      onRestoreGoal={restoreGoal}
      onDeleteGoal={deleteGoalForever}
      tasks={getVisibleTasks()}
      onAddLinkedTask={addLinkedTask}
    />
  );

  return (
    <div className="app">
      <Header
        onShowPricing={openPricing}
        onShowAccount={() => setShowAccount(true)}
        onTogglePomodoro={() => setPomodoroOpen(o => !o)}
        pomodoroOpen={pomodoroOpen}
        onShowAnalytics={() => setViewMode(m => m === 'analytics' ? 'active' : 'analytics')}
        analyticsActive={viewMode === 'analytics'}
        onShowCalendarSync={() => setShowCalendarSync(true)}
      />
      <div className={`app-body${viewMode === 'threads' ? ' app-body--threads' : ''}`}>
        <div className={`container${mainIsCollapsed ? ' container--collapsed' : ''}`}>
          {mainIsCollapsed ? (
            <button
              className="container-rail"
              onClick={() => toggleMainCollapsed(false)}
              title="Expand tasks"
              aria-label="Expand tasks panel"
            >
              <span className="container-rail__chev">»</span>
              <span className="container-rail__icon">✓</span>
              <span className="container-rail__label">Tasks</span>
            </button>
          ) : (
          <>
          {user && user.email_verified === false && <VerifyBanner />}
          {calendarConnectNotice && (
            <div className="calendar-connected-banner">
              📅 Google Calendar connected successfully!
            </div>
          )}
          {dataSyncing && (
            <div className="sync-banner" role="status">
              Syncing your tasks…
            </div>
          )}
          {limitError && (
            <div className="limit-banner">
              {limitError}{' '}
              <button className="limit-upgrade-btn" onClick={openPricing}>Upgrade now</button>
            </div>
          )}

          {/* Hat bar */}
          <HatBar
            hats={hats}
            selectedHatIds={selectedHatIds}
            onToggleHat={toggleHat}
            onHatsChange={setHats}
            onHatDeleted={hatDeleted}
          />

          {/* View tabs */}
          <div className="view-controls">
            <button className={`view-btn ${viewMode === 'active' ? 'active' : ''}`} onClick={() => setViewMode('active')}>
              Tasks
            </button>
            <button className={`view-btn ${viewMode === 'categories' ? 'active' : ''}`} onClick={() => setViewMode('categories')}>
              Category
            </button>
            <button className={`view-btn ${viewMode === 'timebox' ? 'active' : ''}`} onClick={() => setViewMode('timebox')}>
              Timebox
            </button>
            <button className={`view-btn view-btn--mobile-only ${viewMode === 'threads' ? 'active' : ''}`} onClick={() => setViewMode('threads')}>
              Threads
            </button>
            <button
              className="view-collapse"
              onClick={() => toggleMainCollapsed(true)}
              title="Collapse tasks panel"
              aria-label="Collapse tasks panel"
            >«</button>
          </div>

          <div className="view-content">          {viewMode === 'active' && (
            <>
              {goalsOnTop && goalsStrip}
              {atLimit ? (
                <>
                  <div className="limit-banner" role="status">
                    {threadSaved
                      ? 'Saved in Loose Threads. Finish a task to make room for it.'
                      : 'Your task list is full. New ideas go to Loose Threads, so nothing gets lost.'}{' '}
                    {!nativeApp && <button className="limit-upgrade-btn" onClick={openPricing}>Get unlimited tasks</button>}
                  </div>
                  <TaskForm onAdd={keepAsThread} categories={[]} simple />
                </>
              ) : (
                <TaskForm onAdd={addTask} categories={getCategories()} hats={hats} />
              )}
              {(getVisibleTasks().length > 1 || filter !== 'all') && <TaskFilters
                filter={filter}
                setFilter={setFilter}
                categories={getCategories()}
                selectedCategory={selectedCategory}
                setSelectedCategory={setSelectedCategory}
                selectedPriority={selectedPriority}
                setSelectedPriority={setSelectedPriority}
              />}
              <TaskList
                tasks={getFilteredTasks()}
                onUpdate={updateTask}
                onDelete={deleteTask}
                onMarkDone={markDone}
                onReorder={reorderTasks}
                onCategoryClick={(category) => {
                  setViewMode('categories');
                  setTimeout(() => {
                    const el = document.querySelector(`[data-category="${category}"]`);
                    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                  }, 100);
                }}
                onPinPomodoro={(task) => { setPomodoroTask(task); setPomodoroOpen(true); }}
                viewMode="active"
                hats={hats}
                onBulkDone={bulkMarkDone}
                onBulkDelete={bulkDelete}
                onBulkUpdate={bulkUpdate}
              />
              {goalsOnTop === false && goalsStrip}
              <Stats tasks={getVisibleTasks()} doneTasks={doneTasks} />
              {(subscription?.tier === 'premium') && (
                <TodayWins doneTasks={doneTasks} onUnmarkDone={unmarkDone} />
              )}
              <CompletedSection doneTasks={doneTasks} onUnmarkDone={unmarkDone} />
            </>
          )}

          {viewMode === 'categories' && (
            <CategoriesView
              categories={getCategories()}
              tasks={getVisibleTasks()}
              onUpdate={updateTask}
              onDelete={deleteTask}
              onMarkDone={markDone}
              onAddTask={addTask}
              categoryOrder={categoryOrder}
              onReorderCategories={saveCategoryOrder}
              hats={hats}
              onBulkDone={bulkMarkDone}
              onBulkDelete={bulkDelete}
              onBulkUpdate={bulkUpdate}
            />
          )}

          {viewMode === 'timebox' && (
            <TimeboxView
              tasks={getVisibleTasks()}
              hats={hats}
              onUpdate={updateTask}
              onAddTask={addTask}
              onApplyTaskUpdates={applyTaskUpdates}
              onMarkDone={markDone}
              maxHistoryDays={subscription?.tier === 'premium' ? 90 : 14}
              onSyncToCalendar={subscription?.tier === 'premium' ? handleSyncToCalendar : null}
              onCalendarDeleteEvent={subscription?.tier === 'premium' ? handleCalendarDeleteEvent : null}
              calendarConnected={calendarConnected}
              calendarSyncNonce={calendarSyncNonce}
              autoRemovesEvents={autoRemovesEvents}
              canEditMeetings={subscription?.tier === 'premium'
                && calendarConns.some(c => c.provider === 'google' && c.prefs?.edit_meetings)}
              onPinPomodoro={subscription?.tier && subscription.tier !== 'free'
                ? (task) => { setPomodoroTask(task); setPomodoroOpen(true); }
                : null}
            />
          )}

          {viewMode === 'analytics' && (
            <AnalyticsView onShowPricing={openPricing} />
          )}
          </div>{/* end view-content */}
          </>
          )}
        </div>
        <LooseThreads />
        <AIHub
          docked
          hatId={selectedHatIds.size === 1 ? [...selectedHatIds][0] : null}
          tasks={tasks}
          onTasksChanged={() => {
            fetchTasks();
            fetchDoneTasks();
            fetchGoals();
            refreshSubscription();
          }}
        />
      </div>

      <UndoToast task={justDeleted} onUndo={undo} />
      <AppFooter showTour />
      <Onboarding user={user} />

      {showCalendarSync && (
        <CalendarSync
          hats={hats}
          onClose={() => setShowCalendarSync(false)}
          onPrefsChanged={(conns) => { setCalendarConns(conns); setCalendarSyncNonce(n => n + 1); }}
          onSyncComplete={(updatedTasks) => {
            if (updatedTasks?.length) {
              const map = {};
              updatedTasks.forEach(t => { map[t.id] = t; });
              setTasks(prev => prev.map(t => map[t.id] ? { ...t, ...map[t.id] } : t));
            }
            setCalendarConnected(true);
            setCalendarSyncNonce(n => n + 1);
          }}
        />
      )}

      {pomodoroOpen && (
        <PomodoroTimer
          pinnedTask={pomodoroTask}
          onClose={() => setPomodoroOpen(false)}
          onClearPin={() => setPomodoroTask(null)}
          onSessionComplete={handlePomodoroComplete}
        />
      )}
    </div>
  );
}

// URL hash so register/login/guest is bookmarkable and obvious (#register, #login, #guest)
function readAuthFromHash() {
  if (typeof window === 'undefined') {
    return { guestMode: false, authView: 'login', resetToken: null };
  }
  const raw = (window.location.hash || '').replace(/^#/, '');
  const [path, query] = raw.split('?');
  const pathLower = path.toLowerCase();

  if (pathLower === 'reset-password') {
    const params = new URLSearchParams(query || '');
    const token = params.get('token') || null;
    return { guestMode: false, authView: 'reset-password', resetToken: token };
  }
  if (pathLower === 'verify-email') {
    const params = new URLSearchParams(query || '');
    const token = params.get('token') || null;
    return { guestMode: false, authView: 'verify-email', resetToken: token };
  }
  if (pathLower === 'register' || pathLower === 'signup') {
    return { guestMode: false, authView: 'register', resetToken: null };
  }
  if (pathLower === 'guest') {
    return { guestMode: true, authView: 'login', resetToken: null };
  }
  return { guestMode: false, authView: 'login', resetToken: null };
}

// ---- Root with auth gate ----
function AppRoot() {
  const { user, loading } = useAuth();
  useState(readPlanFromHash);   // once, before the hash is read or cleared
  const { guestMode: hGuest, authView: hView, resetToken: hToken } = readAuthFromHash();
  const [authView, setAuthView] = useState(hView);
  const [guestMode, setGuestMode] = useState(hGuest);
  const [resetToken, setResetToken] = useState(hToken);

  // Keep guest/login/register in sync with #guest / #register / #login (hooks must run before any return)
  useEffect(() => {
    if (user) return;
    const onHash = () => {
      const { guestMode: g, authView: v, resetToken: t } = readAuthFromHash();
      setGuestMode(g);
      setAuthView(v);
      setResetToken(t);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [user]);

  const goRegister = useCallback(() => {
    setGuestMode(false);
    setAuthView('register');
    const plan = getPlanChoice();
    window.location.hash = plan ? `register?plan=${plan}` : 'register';
    window.scrollTo(0, 0);
  }, []);

  const goLogin = useCallback(() => {
    setGuestMode(false);
    setAuthView('login');
    window.location.hash = 'login';
    window.scrollTo(0, 0);
  }, []);

  const goGuest = useCallback(() => {
    setGuestMode(true);
    setAuthView('login');
    setPlanChoice(null);
    window.location.hash = 'guest';
    window.scrollTo(0, 0);
  }, []);

  const onAuthViewSwitch = useCallback((view) => {
    if (view === 'register') {
      goRegister();
    } else {
      goLogin();
    }
  }, [goRegister, goLogin]);

  if (loading) {
    return (
      <div className="app">
        <div className="loading">Loading…</div>
      </div>
    );
  }

  // Allow verify-email page even when logged in (user clicks link from inbox)
  if (authView === 'verify-email' && resetToken) {
    return <VerifyEmailPage token={resetToken} onGoLogin={goLogin} />;
  }

  // Set/reset password works signed in too: the Premium trial's "Set your
  // password" email is often opened on the device they're already signed in on.
  if (user && authView === 'reset-password' && resetToken) {
    return <ResetPasswordPage token={resetToken}
      onGoLogin={() => { window.history.replaceState({}, '', '/app'); setAuthView('login'); setResetToken(null); }} />;
  }

  if (!user) {
    if (authView === 'verify-email' && resetToken) {
      return <VerifyEmailPage token={resetToken} onGoLogin={goLogin} />;
    }
    if (authView === 'reset-password' && resetToken) {
      return <ResetPasswordPage token={resetToken} onGoLogin={goLogin} />;
    }
    if (guestMode) {
      return (
        <GuestTaskApp
          onSignUp={goRegister}
          onLogin={goLogin}
        />
      );
    }
    return authView === 'login'
      ? <LoginPage onSwitch={onAuthViewSwitch} onGuest={goGuest} onRegister={goRegister} />
      : <RegisterPage onSwitch={onAuthViewSwitch} onGuest={goGuest} />;
  }

  return <TaskApp />;
}

function App() {
  // /coach serves the AI Coaching Hub as a standalone app with its own
  // sign-in (same accounts). Pathname is fixed for the page's lifetime,
  // so branching here (outside any hooks) is safe.
  const path = typeof window !== 'undefined' ? window.location.pathname.replace(/\/+$/, '') : '';
  // /plan is "Plan your year": a guided goal-setting activity with its own
  // sign-in, for new and existing users.
  let page = <AppRoot />;
  if (path === '/coach' || path.startsWith('/coach/')) page = <CoachApp />;
  else if (path === '/plan') page = <PlanPage />;
  return (
    <AuthProvider>
      {page}
    </AuthProvider>
  );
}

export default App;
