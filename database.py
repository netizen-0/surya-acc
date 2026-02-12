import sqlite3
from config import DB_FILE, MONGO_URI

# If MONGO_URI is set, use the MongoDB implementation
if MONGO_URI:
    print("🚀 Using MongoDB Backend")
    from database_mongo import Database
    db = Database()
else:
    print("📂 Using SQLite Backend")
    
    class Database:
        def __init__(self, db_file=DB_FILE):
            self.db_file = db_file
            self.init_db()
    
        def get_connection(self):
            return sqlite3.connect(self.db_file, check_same_thread=False)
    
        def init_db(self):
            conn = self.get_connection()
            cursor = conn.cursor()
            
            # User Table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    balance REAL DEFAULT 0.0,
                    currency TEXT DEFAULT 'INR',
                    is_authorized BOOLEAN DEFAULT 0,
                    joined_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    deg_coins REAL DEFAULT 0.0,
                    referred_by INTEGER DEFAULT NULL,
                    total_referrals INTEGER DEFAULT 0,
                    total_coins_earned REAL DEFAULT 0.0,
                    discount REAL DEFAULT 0.0
                )
            ''')
            
            # Migration: Check columns
            try:
                cursor.execute("SELECT currency FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN currency TEXT DEFAULT 'INR'")
            
            try:
                cursor.execute("SELECT is_authorized FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN is_authorized BOOLEAN DEFAULT 0")
    
            try:
                cursor.execute("SELECT discount FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN discount REAL DEFAULT 0.0")
                
            # Referral System Migrations
            try:
                cursor.execute("SELECT deg_coins FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN deg_coins REAL DEFAULT 0.0")
                
            try:
                cursor.execute("SELECT referred_by FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER DEFAULT NULL")
                
            try:
                cursor.execute("SELECT total_referrals FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN total_referrals INTEGER DEFAULT 0")
                
            try:
                cursor.execute("SELECT total_coins_earned FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN total_coins_earned REAL DEFAULT 0.0")
    
                
            conn.commit()
    
            # Categories Table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    discount REAL DEFAULT 0.0
                )
            ''')
            
            # Migration for existing categories
            try:
                 cursor.execute("SELECT discount FROM categories LIMIT 1")
            except sqlite3.OperationalError:
                 cursor.execute("ALTER TABLE categories ADD COLUMN discount REAL DEFAULT 0.0")
    
            # Products Table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category_id INTEGER,
                    name TEXT NOT NULL,
                    description TEXT,
                    price REAL NOT NULL,
                    FOREIGN KEY (category_id) REFERENCES categories (id)
                )
            ''')
    
            # Stock Table (Accounts/Data)
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS stock (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER,
                    data TEXT NOT NULL,
                    is_sold BOOLEAN DEFAULT 0,
                    FOREIGN KEY (product_id) REFERENCES products (id)
                )
            ''')
    
            # Orders Table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    product_id INTEGER,
                    data TEXT,
                    amount REAL,
                    order_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users (user_id),
                    FOREIGN KEY (product_id) REFERENCES products (id)
                )
            ''')
            
            # App Config Table (for Topic IDs etc)
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS app_config (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            ''')
            
            conn.commit()
            conn.close()
    
        # --- User Methods ---
        def add_user(self, user_id, username, full_name, referrer_id=None):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                # Check if user already exists
                cursor.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
                if cursor.fetchone():
                    # User already exists, don't update
                    return
                
                # Insert new user with referrer
                cursor.execute("INSERT INTO users (user_id, username, full_name, referred_by) VALUES (?, ?, ?, ?)", 
                             (user_id, username, full_name, referrer_id))
                
                # If referred, increment referrer's total_referrals
                if referrer_id:
                    cursor.execute("UPDATE users SET total_referrals = total_referrals + 1 WHERE user_id = ?", (referrer_id,))
                
                conn.commit()
            finally:
                conn.close()
    
    
        def get_user(self, user_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
                return cursor.fetchone()
            finally:
                conn.close()
                
        def add_balance(self, user_id, amount):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
                conn.commit()
            finally:
                conn.close()
                
        def get_balance(self, user_id):
            user = self.get_user(user_id)
            return user[3] if user else 0.0
    
        def set_balance(self, user_id, amount):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE users SET balance = ? WHERE user_id = ?", (amount, user_id))
                conn.commit()
            finally:
                conn.close()
    
        def get_all_user_balances(self):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT user_id, username, full_name, balance FROM users")
                return cursor.fetchall()
            finally:
                conn.close()
    
        def clear_all_user_balances(self):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE users SET balance = 0")
                conn.commit()
            finally:
                conn.close()
    
        def get_user_stats(self):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT COUNT(*), SUM(balance) FROM users")
                row = cursor.fetchone()
                return {"total_users": row[0] or 0, "total_balance": row[1] or 0}
            finally:
                conn.close()
    
        def set_currency(self, user_id, currency):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE users SET currency = ? WHERE user_id = ?", (currency, user_id))
                conn.commit()
            finally:
                conn.close()
    
        def get_user_ids(self):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT user_id FROM users")
                return [row[0] for row in cursor.fetchall()]
            finally:
                conn.close()
    
        # --- Order History ---
        def get_user_orders(self, user_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                # Join with products to get product name
                query = """
                    SELECT o.order_date, p.name, o.amount, o.data
                    FROM orders o
                    JOIN products p ON o.product_id = p.id
                    WHERE o.user_id = ?
                    ORDER BY o.order_date DESC
                """
                cursor.execute(query, (user_id,))
                return cursor.fetchall()
            finally:
                conn.close()
    
        # --- Shop Methods ---
        def add_category(self, name):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("INSERT INTO categories (name, discount) VALUES (?, 0.0)", (name,))
                conn.commit()
            except sqlite3.IntegrityError:
                pass # Already exists
            finally:
                conn.close()
    
        def delete_category(self, cat_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                # Delete Stock first
                cursor.execute("DELETE FROM stock WHERE product_id IN (SELECT id FROM products WHERE category_id = ?)", (cat_id,))
                # Delete Products
                cursor.execute("DELETE FROM products WHERE category_id = ?", (cat_id,))
                # Delete Category
                cursor.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
                conn.commit()
                return True
            finally:
                conn.close()
                
        def get_categories(self):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT * FROM categories")
                return cursor.fetchall()
            finally:
                conn.close()
    
        def get_category(self, cat_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT * FROM categories WHERE id = ?", (cat_id,))
                return cursor.fetchone()
            finally:
                conn.close()
    
        def get_active_categories(self, is_admin=False):
            # Only return categories that have at least one product with stock > 0
            # Unless is_admin is True, then return all.
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                if is_admin:
                     cursor.execute("SELECT id, name FROM categories")
                else:
                    query = """
                        SELECT DISTINCT c.id, c.name 
                        FROM categories c
                        JOIN products p ON c.id = p.category_id
                        JOIN stock s ON p.id = s.product_id
                        WHERE s.is_sold = 0
                    """
                    cursor.execute(query)
                return cursor.fetchall()
            finally:
                conn.close()
                
        def add_product(self, category_id, name, description, price):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("INSERT INTO products (category_id, name, description, price) VALUES (?, ?, ?, ?)", (category_id, name, description, price))
                conn.commit()
            finally:
                conn.close()
    
        def get_products(self, category_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT * FROM products WHERE category_id = ?", (category_id,))
                return cursor.fetchall()
            finally:
                conn.close()
    
        def get_active_products(self, category_id, is_admin=False):
            # Only return products that have stock > 0, unless admin
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                if is_admin:
                    query = """
                        SELECT p.*, c.discount as cat_discount
                        FROM products p
                        JOIN categories c ON p.category_id = c.id
                        WHERE p.category_id = ?
                    """
                    cursor.execute(query, (category_id,))
                else:
                    query = """
                        SELECT DISTINCT p.*, c.discount as cat_discount
                        FROM products p
                        JOIN categories c ON p.category_id = c.id
                        JOIN stock s ON p.id = s.product_id
                        WHERE p.category_id = ? AND s.is_sold = 0
                    """
                    cursor.execute(query, (category_id,))
                return cursor.fetchall()
            finally:
                conn.close()
                
        def get_product(self, product_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT * FROM products WHERE id = ?", (product_id,))
                return cursor.fetchone()
            finally:
                conn.close()
    
        def add_stock(self, product_id, data):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("INSERT INTO stock (product_id, data) VALUES (?, ?)", (product_id, data))
                conn.commit()
            finally:
                conn.close()

        def consume_unsold_stock(self, product_id):
            """
            Consume (mark sold) one unsold stock item.
            Used for automatic replacement of corrupted delivered sessions.
            """
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT id, data FROM stock WHERE product_id = ? AND is_sold = 0 LIMIT 1",
                    (product_id,)
                )
                row = cursor.fetchone()
                if not row:
                    return None
                stock_id, data = row
                cursor.execute("UPDATE stock SET is_sold = 1 WHERE id = ?", (stock_id,))
                conn.commit()
                return data
            finally:
                conn.close()
                
        def consume_unsold_stock_bulk(self, product_id, limit=None):
            """
            Consume (mark sold) multiple unsold stock items.
            If limit is None, consume all available.
            Returns list of data strings.
            """
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                if limit is None:
                    cursor.execute(
                        "SELECT id, data FROM stock WHERE product_id = ? AND is_sold = 0",
                        (product_id,)
                    )
                else:
                    cursor.execute(
                        "SELECT id, data FROM stock WHERE product_id = ? AND is_sold = 0 LIMIT ?",
                        (product_id, limit)
                    )
                rows = cursor.fetchall()
                if not rows:
                    return []
                ids = [row[0] for row in rows]
                placeholders = ",".join("?" for _ in ids)
                cursor.execute(
                    f"UPDATE stock SET is_sold = 1 WHERE id IN ({placeholders})",
                    ids
                )
                conn.commit()
                return [row[1] for row in rows]
            finally:
                conn.close()
                
        def get_stock_count(self, product_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT COUNT(*) FROM stock WHERE product_id = ? AND is_sold = 0", (product_id,))
                return cursor.fetchone()[0]
            finally:
                conn.close()
    
        def delete_unsold_stock(self, product_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("DELETE FROM stock WHERE product_id = ? AND is_sold = 0", (product_id,))
                rows = cursor.rowcount
                conn.commit()
                return rows
            finally:
                conn.close()
    
        def update_price(self, product_id, new_price):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE products SET price = ? WHERE id = ?", (new_price, product_id))
                conn.commit()
            finally:
                conn.close()
    
        def set_authorized(self, user_id, status):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                val = 1 if status else 0
                cursor.execute("UPDATE users SET is_authorized = ? WHERE user_id = ?", (val, user_id))
                conn.commit()
            finally:
                conn.close()
    
        def set_discount(self, user_id, discount):
            """Set User Personal Discount"""
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE users SET discount = ? WHERE user_id = ?", (discount, user_id))
                conn.commit()
            finally:
                conn.close()
    
        def set_category_discount(self, cat_id, discount):
            """Set Category Discount"""
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE categories SET discount = ? WHERE id = ?", (discount, cat_id))
                conn.commit()
            finally:
                conn.close()
    
        def get_category_discount(self, cat_id):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT discount FROM categories WHERE id = ?", (cat_id,))
                res = cursor.fetchone()
                return res[0] if res else 0.0
            finally:
                conn.close()
    
                
        def get_discount(self, user_id):
            user = self.get_user(user_id)
            if user and len(user) > 11:
                return user[11]
            return 0.0
    
        def buy_item(self, user_id, product_id, quantity=1):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                # Check authorization
                cursor.execute("SELECT balance, is_authorized FROM users WHERE user_id = ?", (user_id,))
                user_res = cursor.fetchone()
                if not user_res: return None, "User not found"
                
                balance, is_auth = user_res
                
                # Check price
                cursor.execute("SELECT price FROM products WHERE id = ?", (product_id,))
                price = cursor.fetchone()[0]
                
                # Apply Discount
                cursor.execute("SELECT discount FROM users WHERE user_id = ?", (user_id,))
                disc_res = cursor.fetchone()
                discount = disc_res[0] if disc_res else 0.0
                
                final_price_per_item = price
                if discount > 0:
                    final_price_per_item = price * (1 - discount / 100)
                    
                total_price = final_price_per_item * quantity
                
                if not is_auth and balance < total_price:
                    return None, f"Insufficient balance. Need {total_price:.2f}, have {balance}"
                
                # Get stock (Check if enough items exist)
                cursor.execute("SELECT id, data FROM stock WHERE product_id = ? AND is_sold = 0 LIMIT ?", (product_id, quantity))
                items = cursor.fetchall()
                
                if len(items) < quantity:
                    return None, f"Insufficient stock. Only {len(items)} available."
                
                purchased_data = []
                
                # Process each item
                for item in items:
                    stock_id, data = item
                    purchased_data.append(data)
                    
                    # Mark as sold
                    cursor.execute("UPDATE stock SET is_sold = 1 WHERE id = ?", (stock_id,))
                    
                    # Log order (Use original price for record, or discounted? Maybe discounted amount paid)
                    cursor.execute("INSERT INTO orders (user_id, product_id, data, amount) VALUES (?, ?, ?, ?)", (user_id, product_id, data, final_price_per_item))
                
                # Deduct balance (once for total)
                if not is_auth:
                    cursor.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (total_price, user_id))
                
                conn.commit()
                
                # Return single string if qty=1, else list
                if quantity == 1:
                    return purchased_data[0], "Success"
                else:
                    return purchased_data, "Success"
                
            except Exception as e:
                conn.rollback()
                return None, str(e)
        # --- Config Methods ---
        def get_config(self, key):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT value FROM app_config WHERE key = ?", (key,))
                row = cursor.fetchone()
                return row[0] if row else None
            finally:
                conn.close()
    
        def set_config(self, key, value):
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("INSERT OR REPLACE INTO app_config (key, value) VALUES (?, ?)", (key, str(value)))
                conn.commit()
            finally:
                conn.close()
        
        # --- Referral System Methods ---
        def add_deg_coins(self, user_id, amount):
            """Add Surya Coins to user account"""
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE users SET deg_coins = deg_coins + ?, total_coins_earned = total_coins_earned + ? WHERE user_id = ?", 
                             (amount, amount, user_id))
                conn.commit()
            finally:
                conn.close()
        
        def get_deg_coins(self, user_id):
            """Get user's Surya Coins balance"""
            user = self.get_user(user_id)
            if user and len(user) > 7:
                return user[7]  # deg_coins is at index 7
            return 0.0
        
        def get_referral_stats(self, user_id):
            """Get referral statistics for a user"""
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT deg_coins, total_referrals, total_coins_earned FROM users WHERE user_id = ?", (user_id,))
                result = cursor.fetchone()
                if result:
                    return {
                        'deg_coins': result[0] or 0.0,
                        'total_referrals': result[1] or 0,
                        'total_coins_earned': result[2] or 0.0
                    }
                return {'deg_coins': 0.0, 'total_referrals': 0, 'total_coins_earned': 0.0}
            finally:
                conn.close()
        
        def use_deg_coins(self, user_id, amount):
            """Deduct Surya Coins from user account (for discounts)"""
            conn = self.get_connection()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT deg_coins FROM users WHERE user_id = ?", (user_id,))
                result = cursor.fetchone()
                if result and result[0] >= amount:
                    cursor.execute("UPDATE users SET deg_coins = deg_coins - ? WHERE user_id = ?", (amount, user_id))
                    conn.commit()
                    return True
                return False
            finally:
                conn.close()
                
    
        def close(self):
            pass
            
    db = Database()
