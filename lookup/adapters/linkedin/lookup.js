// LinkedIn requests signed inside the page. Registered through cli() by extend().
import { extend } from '../_lookup/layer.js';

const session = 'linkedin';
extend('linkedin/connections', { session });
extend('linkedin/inbox', { session });
extend('linkedin/job-detail', { session });
extend('linkedin/people-search', { session });
extend('linkedin/salesnav-inbox', { session });
extend('linkedin/salesnav-search', { session });
extend('linkedin/salesnav-thread', { session });
extend('linkedin/search', { session });
extend('linkedin/thread-snapshot', { session });
// A write: only the token changes hands. What is sent, and whether, stays with the stock command.
extend('linkedin/salesnav-message', { session });
