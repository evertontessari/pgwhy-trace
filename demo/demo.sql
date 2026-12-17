CREATE SCHEMA demo;

CREATE TABLE demo.orders (
    id integer PRIMARY KEY,
    status text NOT NULL
);

CREATE TABLE demo.order_items (
    id integer PRIMARY KEY,
    order_id integer NOT NULL REFERENCES demo.orders(id),
    product_id integer NOT NULL,
    quantity integer NOT NULL
);

CREATE TABLE demo.inventory (
    id integer PRIMARY KEY,
    product_id integer NOT NULL,
    available integer NOT NULL
);

INSERT INTO demo.orders VALUES (4812, 'pending');
INSERT INTO demo.order_items VALUES (1, 4812, 77, 1);
INSERT INTO demo.inventory VALUES (1, 77, 0);

CREATE FUNCTION demo.reduce_inventory()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE demo.inventory
    SET available = available - (
        SELECT sum(oi.quantity)
        FROM demo.order_items AS oi
        WHERE oi.order_id = NEW.id
          AND oi.product_id = demo.inventory.product_id
    )
    WHERE product_id IN (
        SELECT oi.product_id
        FROM demo.order_items AS oi
        WHERE oi.order_id = NEW.id
    );
    RETURN NEW;
END;
$$;

CREATE FUNCTION demo.cancel_unavailable_order()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE demo.orders
    SET status = 'cancelled'
    WHERE id = (
        SELECT oi.order_id
        FROM demo.order_items AS oi
        WHERE oi.product_id = NEW.product_id
        ORDER BY oi.id
        LIMIT 1
    );
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_reduce_inventory
AFTER UPDATE OF status ON demo.orders
FOR EACH ROW
WHEN (NEW.status = 'approved')
EXECUTE FUNCTION demo.reduce_inventory();

CREATE TRIGGER trg_cancel_unavailable_order
AFTER UPDATE OF available ON demo.inventory
FOR EACH ROW
WHEN (NEW.available < 0)
EXECUTE FUNCTION demo.cancel_unavailable_order();

SELECT pgwhy.enable_table('demo.orders'::regclass);
SELECT pgwhy.enable_table('demo.order_items'::regclass);
SELECT pgwhy.enable_table('demo.inventory'::regclass);

UPDATE demo.orders SET status = 'approved' WHERE id = 4812;

ALTER ROLE pgwhy IN DATABASE pgwhy SET search_path = demo, public;
