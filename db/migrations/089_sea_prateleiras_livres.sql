UPDATE bins SET size_class = NULL, capacity_units = NULL
WHERE size_class IS NOT NULL OR capacity_units IS NOT NULL;
