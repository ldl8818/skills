// LinkedIn Learning requests signed inside the page. Registered through cli() by extend().
import { extend } from '../_lookup/layer.js';

const session = 'linkedin';
extend('linkedin-learning/course', { session });
extend('linkedin-learning/search', { session });
extend('linkedin-learning/trending', { session });
