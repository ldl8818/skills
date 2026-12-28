// Maimai requests signed inside the page. Registered through cli() by extend().
import { extend } from '../_lookup/layer.js';

extend('maimai/search-talents', { session: 'maimai' });
