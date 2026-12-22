-- Demo database for trying out SQL Application.
-- Load it with:  mysql -u root -p < sample/demo.sql
-- It stops with an error, changing nothing, if sqlapp_demo already exists.

SET NAMES utf8mb4;
CREATE DATABASE sqlapp_demo CHARACTER SET utf8mb4;
USE sqlapp_demo;

CREATE TABLE customers (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(100) NOT NULL,
  email VARCHAR(150) UNIQUE,
  city VARCHAR(80),
  status ENUM('active', 'paused', 'closed') NOT NULL DEFAULT 'active',
  birth_date DATE,
  notes TEXT,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE products (
  sku VARCHAR(20) PRIMARY KEY,
  name VARCHAR(100) NOT NULL,
  price DECIMAL(10, 2) NOT NULL,
  stock INT NOT NULL DEFAULT 0,
  tags SET('new', 'sale', 'fragile', 'digital')
);

CREATE TABLE orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  customer_id INT NOT NULL,
  ordered_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  paid BOOLEAN NOT NULL DEFAULT FALSE,
  FOREIGN KEY (customer_id) REFERENCES customers (id)
);

CREATE TABLE order_items (
  order_id INT NOT NULL,
  sku VARCHAR(20) NOT NULL,
  quantity INT NOT NULL DEFAULT 1,
  unit_price DECIMAL(10, 2) NOT NULL,
  line_total DECIMAL(12, 2) AS (quantity * unit_price) STORED,
  PRIMARY KEY (order_id, sku),
  FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE,
  FOREIGN KEY (sku) REFERENCES products (sku)
);

CREATE VIEW order_totals AS
  SELECT o.id AS order_id, c.name AS customer, o.ordered_at, SUM(i.line_total) AS total
  FROM orders o
  JOIN customers c ON c.id = o.customer_id
  LEFT JOIN order_items i ON i.order_id = o.id
  GROUP BY o.id, c.name, o.ordered_at;

INSERT INTO customers (name, email, city, status, birth_date, notes, created_at) VALUES
  ('Anna Nováková', 'anna@example.com', 'Praha', 'active', '1988-04-12', 'Prefers email.', '2026-01-08 09:15:00'),
  ('Ben Carter', 'ben@example.com', 'Leeds', 'active', '1975-11-30', NULL, '2026-01-21 14:02:00'),
  ('Chiara Russo', 'chiara@example.com', 'Torino', 'paused', NULL, 'On holiday until March.', '2026-02-03 11:40:00'),
  ('Dmitri Orlov', NULL, 'Riga', 'closed', '1969-06-05', '', '2026-02-17 16:25:00'),
  ('Eva Lind', 'eva@example.com', NULL, 'active', '1994-09-21', NULL, '2026-03-09 08:55:00'),
  ('Farid Haddad', 'farid@example.com', 'Lyon', 'active', '1983-01-17', 'Wholesale pricing.', '2026-04-14 10:30:00');

INSERT INTO products (sku, name, price, stock, tags) VALUES
  ('MUG-01', 'Stoneware mug', 14.50, 120, 'fragile'),
  ('LAMP-07', 'Desk lamp', 49.00, 18, 'new,fragile'),
  ('NOTE-A5', 'Dotted notebook A5', 8.90, 340, NULL),
  ('EBOOK-3', 'SQL field guide (e-book)', 19.00, 0, 'digital,sale');

INSERT INTO orders (customer_id, ordered_at, paid) VALUES
  (1, '2026-05-02 10:12:00', TRUE),
  (2, '2026-05-03 17:45:00', TRUE),
  (1, '2026-05-19 09:05:00', FALSE),
  (6, '2026-06-01 13:20:00', FALSE);

INSERT INTO order_items (order_id, sku, quantity, unit_price) VALUES
  (1, 'MUG-01', 2, 14.50),
  (1, 'NOTE-A5', 3, 8.90),
  (2, 'LAMP-07', 1, 49.00),
  (3, 'EBOOK-3', 1, 19.00),
  (4, 'MUG-01', 24, 12.00);
