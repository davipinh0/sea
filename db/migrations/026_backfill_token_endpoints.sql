UPDATE wms_tokens
   SET endpoints = ARRAY[
         'events.poll',
         'events.ack',
         'events.types',
         'events.schema',
         'snapshot.inventory'
       ]::TEXT[]
 WHERE endpoints = '{}'::TEXT[];
