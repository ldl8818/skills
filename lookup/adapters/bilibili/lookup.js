// lookup addition to the stock Bilibili search. Registered through cli() by extend().
import { extend } from '../_lookup/layer.js';

extend('bilibili/search', {
    result(value) {
        // Video search also returns paid courses (type "ketang"), which have no BV ID; stock rejects the page.
        const list = [value?.result, value?.data?.result].find(Array.isArray);
        if (list) list.splice(0, list.length, ...list.filter(item => item?.type !== 'ketang'));
    },
});
