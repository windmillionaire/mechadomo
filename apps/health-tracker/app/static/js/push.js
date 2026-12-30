/* Health Tracker — Web Push Lifecycle Adapter (delegates to shared toolbox-ui push.js) */

import {
  detectDeviceLabel,
  disablePushOnThisDevice as disableCorePushOnThisDevice,
  getCurrentBrowserPushSubscription,
  isIosBrowser,
  isStandalonePwa,
  showToast,
  subIdForEndpoint,
  syncPushSubscriptionOnLoad,
  urlBase64ToUint8Array,
} from "toolbox-ui";
import { state } from "./state.js";

export {
  detectDeviceLabel,
  getCurrentBrowserPushSubscription,
  isIosBrowser,
  isStandalonePwa,
  subIdForEndpoint,
  urlBase64ToUint8Array,
};

export async function loadPushConfig() {
  const res = await syncPushSubscriptionOnLoad({
    onExpiredToast: () => {
      showToast("A push subscription expired. Re-enable Push Reminders in Settings.", { tone: "warm" });
    },
  });
  state.pushConfig = res.config;
  state.pushSubscribedOnThisDevice = res.subscribedOnThisDevice;
  state.pushCurrentEndpoint = res.endpoint;
  return res;
}

export async function disablePushOnThisDevice({ silent = false } = {}) {
  await disableCorePushOnThisDevice({ silent });
  state.pushSubscribedOnThisDevice = false;
  state.pushCurrentEndpoint = "";
}
