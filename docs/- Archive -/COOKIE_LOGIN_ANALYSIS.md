# Cookie Injection & Login Feature Analysis

## Current Implementation

### Cookie Injection Methods

The app uses **two methods** to inject the session cookie:

1. **QNetworkCookie via Cookie Store** (`_import_session_cookie`):
   - Sets cookie in the HTTP cookie store via `cookie_store.setCookie()`
   - Sets for both `.bandcamp.com` and `bandcamp.com` domains
   - Sets expiration to 1 year in the future
   - **Missing**: HttpOnly, Secure, SameSite attributes

2. **JavaScript `document.cookie`** (`_set_session_cookie_via_js`):
   - Sets cookie via JavaScript after page loads
   - Sets for multiple domain formats
   - **Issue**: JavaScript-set cookies may not be sent with HTTP requests if not properly configured

### Login Detection

The app detects login state by:
- Checking for `session` cookie in `document.cookie` (JavaScript)
- Looking for UI indicators (account menu, user links, wishlist/follow buttons)
- If either is found, `is_logged_in = True` and buttons are shown

### The Problem

**Symptoms:**
- Session cookie is set and visible in `document.cookie`
- UI shows logged-in state (wishlist/follow buttons appear)
- But clicking wishlist/follow buttons results in "you still need to login" error

**Root Causes:**

1. **Cookie Attributes Missing**
   - Cookies are not set with `HttpOnly`, `Secure`, or `SameSite` attributes
   - Bandcamp may require these attributes for authentication
   - JavaScript-set cookies may not be sent with HTTP requests

2. **Cookie Store vs JavaScript Cookies**
   - Setting cookies via JavaScript makes them visible to JS but may not be sent in HTTP requests
   - The cookie store method should work, but cookies might not have proper attributes

3. **Missing Additional Cookies**
   - Bandcamp likely requires additional cookies beyond just `session`:
     - CSRF tokens
     - Session validation tokens
     - Device fingerprinting cookies
   - These are set during proper login flow but not when manually injecting session cookie

4. **Session Validation**
   - Bandcamp validates sessions server-side
   - Session might be tied to:
     - IP address
     - User agent
     - Device fingerprint
   - Manually injected session may not match these requirements

5. **Login Confirmation Link**
   - The link `https://bandcamp.com/login_confirmed?id=6601876&sig=...` is a **one-time confirmation link**
   - This link:
     - Confirms the login attempt from that IP/device
     - Properly establishes the session on the server
     - Sets all required cookies (session + CSRF tokens + validation cookies)
     - Links the session to the current device/IP/user agent

## Recommended Solutions

### Solution 1: Use Login Confirmation Link (RECOMMENDED)

**Why this works:**
- The confirmation link properly establishes the session on Bandcamp's servers
- Sets all required cookies automatically
- Links session to current device/IP/user agent
- No manual cookie injection needed

**Implementation:**
1. When user receives email confirmation, they can paste the confirmation link
2. Navigate to the link in the webview
3. This will:
   - Confirm the login attempt
   - Set all required cookies automatically
   - Establish proper session

**Code changes needed:**
- Add option in login dialog to paste confirmation link
- Navigate to link in webview
- Monitor for successful confirmation
- Check login state after confirmation

### Solution 2: Improve Cookie Injection

**Set proper cookie attributes:**
```python
cookie1.setHttpOnly(True)  # If supported
cookie1.setSecure(True)    # For HTTPS
# SameSite might need to be set via JavaScript or may not be supported in PyQt6
```

**Ensure cookies are sent with requests:**
- Verify cookies are in HTTP cookie store (not just JavaScript)
- Check that cookies are sent with AJAX requests
- May need to use request interceptor to add cookies to requests

### Solution 3: Extract All Cookies from Browser

**Instead of just session cookie, extract all Bandcamp cookies:**
- Session cookie
- CSRF tokens
- Validation cookies
- Any other authentication-related cookies

**Implementation:**
- Modify cookie import to accept multiple cookies
- Or extract all cookies from browser automatically
- Set all cookies in cookie store

### Solution 4: Use Request Interceptor

**Intercept all requests and ensure cookies are sent:**
- Create a `QWebEngineUrlRequestInterceptor`
- Add cookies to all requests to bandcamp.com
- Ensure proper headers are set

## Immediate Action Items

1. **Add login confirmation link support** (highest priority)
   - Add field in login dialog for confirmation link
   - Navigate to link in webview
   - This should solve the issue immediately

2. **Improve cookie attributes**
   - Set HttpOnly, Secure flags if supported
   - Ensure cookies are properly set in HTTP cookie store

3. **Debug cookie sending**
   - Add logging to see if cookies are sent with requests
   - Check network requests in dev tools
   - Verify cookies are in request headers

4. **Extract all cookies**
   - Modify cookie import to extract all Bandcamp cookies from browser
   - Not just session, but all authentication-related cookies

## Testing

After implementing fixes, test:
1. Import session cookie → check if wishlist works
2. Use confirmation link → check if wishlist works
3. Extract all cookies from browser → check if wishlist works
4. Check network requests in dev tools to see if cookies are sent

## Technical Notes

### QNetworkCookie Limitations

PyQt6's `QNetworkCookie` may not support all cookie attributes:
- `setHttpOnly()` - may not be available
- `setSecure()` - should be available
- `SameSite` - may need to be set via JavaScript or may not be supported

### Cookie Store vs JavaScript

- **Cookie Store**: Cookies set here should be sent with HTTP requests
- **JavaScript**: Cookies set via `document.cookie` are visible to JS but may not be sent with requests if not properly configured

### Best Practice

For authentication cookies:
1. Set in HTTP cookie store (QNetworkCookie)
2. Set proper attributes (Secure, HttpOnly if possible)
3. Ensure cookies are sent with all requests
4. Use login confirmation link to establish proper session

