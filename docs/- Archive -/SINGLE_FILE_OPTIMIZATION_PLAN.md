# Bandcamp Player - Single File Optimization Plan

**Focus**: Optimizations that improve performance and stability while keeping everything in a single file.

---

## 🎯 Priority Optimizations (Single File)

### Phase 1: Quick Wins (High Impact, Low Risk)

1. **Remove Unnecessary `processEvents()` Calls** ⚠️ HIGH PRIORITY
   - 19+ calls found throughout codebase
   - Most are likely unnecessary
   - Replace with QTimer.singleShot() or signals/slots
   - **Impact**: Better performance, reduced UI freezing

2. **Ensure Timer Cleanup** ⚠️ HIGH PRIORITY
   - Ensure all timers have parent (`QTimer(self)`)
   - Add cleanup in closeEvent/hideEvent methods
   - Stop timers when widgets are destroyed
   - **Impact**: Prevent memory leaks

3. **Consolidate JavaScript Injection** ⚠️ MEDIUM PRIORITY
   - Reduce retry delays further if possible
   - Combine multiple JS calls where possible
   - Add proper error handling
   - **Impact**: Faster page loads, better error handling

4. **Reduce hasattr() Usage** ⚠️ MEDIUM PRIORITY
   - Initialize all attributes in `__init__`
   - Replace defensive checks with direct access where safe
   - **Impact**: Cleaner code, minor performance improvement

5. **Improve Exception Handling** ⚠️ MEDIUM PRIORITY
   - Use specific exceptions
   - Always log errors (never silent failures)
   - Create error handling utilities
   - **Impact**: Better debugging, fewer silent failures

### Phase 2: Code Quality (Medium Impact)

6. **Extract Common Patterns**
   - Create helper methods for repeated code
   - Extract magic numbers to constants
   - Reduce code duplication
   - **Impact**: Better maintainability

7. **Break Down Large Methods**
   - Split methods > 100 lines into smaller functions
   - Extract helper methods
   - **Impact**: Easier to understand and test

8. **Add Type Hints**
   - Gradually add type hints to methods
   - Improve IDE support
   - **Impact**: Better code clarity

---

## 📋 Implementation Checklist

### Immediate Actions
- [ ] Audit all `processEvents()` calls
- [ ] Fix timers without parents
- [ ] Add timer cleanup methods
- [ ] Review and reduce JavaScript retry delays
- [ ] Initialize all attributes in constructors

### Code Quality
- [ ] Extract common patterns
- [ ] Break down large methods
- [ ] Improve exception handling
- [ ] Add type hints gradually

---

## 🚀 Starting Implementation

Let's begin with Phase 1 quick wins!
